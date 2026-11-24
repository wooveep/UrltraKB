"""Transactional helpers for KB mutation paths."""

from __future__ import annotations

import errno
import json
import logging
import os
import shutil
import stat
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path
from threading import RLock
from typing import Callable, Concatenate, ParamSpec, TypeVar

from ultrakb.locks import DelegatedWriteLease, _fsync_directory, _target_mode, atomic_write_json

logger = logging.getLogger(__name__)
P = ParamSpec("P")
T = TypeVar("T")


def _serialized(
    method: Callable[Concatenate[MutationSnapshot, P], T],
) -> Callable[Concatenate[MutationSnapshot, P], T]:
    @wraps(method)
    def call(snapshot: MutationSnapshot, *args: P.args, **kwargs: P.kwargs) -> T:
        with snapshot.journal_guard:
            return method(snapshot, *args, **kwargs)

    return call


class RecoveryRequired(RuntimeError):
    """The KB needs explicit repair before normal reads or writes can resume."""


class DocumentRollbackIsolatedError(RuntimeError):
    """A single-document rollback failed and was isolated without locking the whole KB."""


_KB_METADATA_FILES = frozenset({"wiki/index.md", "index.md"})
_SINGLE_DOC_OP_PREFIXES = ("add", "import", "doc", "compile", "save-answer")


def repair_marker(kb_dir: Path) -> Path:
    return kb_dir / ".ultrakb" / "needs-repair.json"


def isolated_journals_dir(kb_dir: Path) -> Path:
    return kb_dir / ".ultrakb" / "isolated-journals"


def _touches_kb_metadata(kb_dir: Path, entries: dict[Path, Path | None]) -> bool:
    root = kb_dir.resolve()
    for target in entries:
        try:
            rel = target.resolve().relative_to(root).as_posix()
        except ValueError:
            return True
        if rel == ".ultrakb" or rel.startswith(".ultrakb/") or rel in _KB_METADATA_FILES:
            return True
        if rel in {"wiki", "raw"}:
            return True
    return False


def _is_single_document_operation(
    kb_dir: Path, operation: str, entries: dict[Path, Path | None]
) -> bool:
    if not entries or _touches_kb_metadata(kb_dir, entries):
        return False
    op = operation.strip().lower()
    return any(op == prefix or op.startswith(prefix) for prefix in _SINGLE_DOC_OP_PREFIXES)


def isolate_failed_journal(
    kb_dir: Path, snapshot: MutationSnapshot, error: BaseException | None = None
) -> Path:
    """Quarantine one failed document journal so the rest of the KB stays writable."""
    from ultrakb.compilation_report import report_diagnostic
    from ultrakb.validation_policy import DiagnosticItem, PipelineStage, ValidationSeverity

    target_dir = isolated_journals_dir(kb_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    record = snapshot._journal_data("isolated")
    if error is not None:
        record["error_type"] = type(error).__name__
        record["error_message"] = str(error)
    dest = target_dir / snapshot.journal_path.name
    try:
        atomic_write_json(dest, record)
        snapshot.journal_path.unlink(missing_ok=True)
    except Exception:
        logger.warning("Could not move isolated journal %s", snapshot.journal_path.name)
    report_diagnostic(
        DiagnosticItem(
            code="document_rollback_isolated",
            severity=ValidationSeverity.SOFT_WARNING,
            stage=PipelineStage.PUBLISHING.value,
            message=(
                f"单文档操作 {snapshot.operation} 回滚失败，"
                f"已隔离日志 {snapshot.journal_path.name}，未锁定整库写入"
            ),
            target_path=str(dest),
            repair_action="isolated_document_journal",
            recoverable=True,
        )
    )
    return dest


def mark_needs_repair(kb_dir: Path, journal_path: Path, error: BaseException | None = None) -> None:
    """Retain a durable repair gate without masking the fatal recovery category."""
    details = {"journal": journal_path.name}
    if error is not None:
        details["error_type"] = type(error).__name__
    try:
        atomic_write_json(repair_marker(kb_dir), details)
    except Exception:
        logger.error("Could not persist repair marker; active journal retained")


def _apply_mode(path: Path, mode: int) -> None:
    """Set ``path``'s permission bits (no-op where ``os.chmod`` is absent)."""
    if hasattr(os, "chmod"):
        os.chmod(path, mode)


def _fsync_file(path: Path) -> None:
    """Best-effort fsync of a file's data, for durability after a rename.

    Opens read+write so ``FlushFileBuffers`` works on Windows (a read-only
    handle can be denied). Best-effort: a failure here only weakens durability
    of already-written bytes (the OS write-back still flushes them); it must
    not fail the publish.
    """
    try:
        with open(path, "r+b") as fh:
            os.fsync(fh.fileno())
    except OSError:
        pass


def _hardlink_or_copy(src: str, dst: str) -> None:
    """``copytree`` copy_function that hardlinks (O(1), shares the inode).

    Used for directory backups the caller has marked hardlink-safe — trees
    whose writers all go through atomic temp+replace (so the live file moves
    to a new inode) or that are append-only across documents. The hardlink
    backup then keeps pointing at the old inode while the live tree is
    mutated, so rollback restores the pre-mutation bytes without copying them
    up front. Falls back to a real copy on EXDEV/EPERM/EACCES — cross-device,
    a filesystem that forbids hardlinks, or (Windows) an ACL / cloud-sync
    folder (OneDrive/Dropbox) that blocks CREATE_HARD_LINK. If the copy also
    fails it surfaces the real error.
    """
    src_path = Path(src)
    dst_path = Path(dst)
    try:
        os.link(src_path, dst_path)
    except OSError as exc:
        if exc.errno not in (errno.EXDEV, errno.EPERM, errno.EACCES):
            raise
        shutil.copy2(src_path, dst_path)


def _copy_file_atomic(src: Path, dest: Path, *, preserve_mode: bool = False) -> None:
    """Stream ``src`` to ``dest`` through a temp file, then atomically replace.

    Streams (never buffers the whole file) so copying a large raw PDF does
    not spike peak memory. The temp-file + ``os.replace`` means a torn
    intermediate state can never be observed at ``dest``. Used by snapshot
    backup creation, rollback restore, and the cross-filesystem fallback of
    :func:`_publish_staged_file` — so every byte copy in this module shares
    one atomic, streaming, durable semantic: the parent directory is fsynced
    and publication carries the destination's mode. Snapshot/restore callers
    preserve the source mode so a private credential never becomes public.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Capture the destination mode before the temp file shadows it: a brand-
    # new file gets the process umask mode (0o666 & ~umask), an existing file
    # keeps its current mode — the same rule ``atomic_write_bytes`` applies.
    mode = stat.S_IMODE(src.stat().st_mode) if preserve_mode else _target_mode(dest)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=dest.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out, src.open("rb") as inp:
            shutil.copyfileobj(inp, out)
            out.flush()
            os.fsync(out.fileno())
        _apply_mode(tmp_path, mode)
        os.replace(tmp_path, dest)
        _fsync_directory(dest.parent)
    finally:
        tmp_path.unlink(missing_ok=True)


def _publish_staged_file(src: Path, dest: Path) -> None:
    """Publish one staged file into its live-KB location.

    Staging sits on the same filesystem as ``raw/`` and ``wiki/sources/``, so
    an O(1) atomic ``os.replace`` (rename) is used instead of streaming the
    bytes — a full copy + fsync per published file was the old per-file cost.
    Only on ``EXDEV`` (staging and the live KB genuinely on different devices)
    does it fall back to :func:`_copy_file_atomic`. Both branches leave the
    result durable (file data + parent dir fsynced) and at the umask mode.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    mode = _target_mode(dest)
    try:
        os.replace(src, dest)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        _copy_file_atomic(src, dest)  # already fsyncs data + dir + sets mode
        return
    _apply_mode(dest, mode)
    # Parity with _copy_file_atomic: the renamed inode's data may still be in
    # the page cache. Without this, a crash right after publish can leave a
    # 0-byte / stale raw or source file that committed metadata points at,
    # even though the directory entry (fsynced below) survived.
    _fsync_file(dest)
    _fsync_directory(dest.parent)


@dataclass
class MutationSnapshot:
    """Snapshot of final KB paths touched by a mutation attempt."""

    kb_dir: Path
    backup_dir: Path
    journal_path: Path
    operation: str
    details: dict = field(default_factory=dict)
    entries: dict[Path, Path | None] = field(default_factory=dict)
    attempts: int = 0
    # Dirs whose backup was hardlinked (in-process only; not persisted, so a
    # crash-rebuilt snapshot leaves this empty and rollback falls back to the
    # safe full-copy path). Drives O(touched) rollback via inode-diff restore.
    hardlinked_dirs: set[Path] = field(default_factory=set)
    publication: dict | None = None
    parent_journal: str | None = None
    publication_active: bool = False
    journal_guard: RLock = field(default_factory=RLock, repr=False, compare=False)
    cleanup_paths: list[str] = field(default_factory=list)

    def _journal_data(self, status: str) -> dict:
        return {
            "version": 1,
            "operation": self.operation,
            "status": status,
            "kb_dir": str(self.kb_dir),
            "backup_dir": str(self.backup_dir),
            "details": self.details,
            "attempts": self.attempts,
            "publication": self.publication,
            "parent_journal": self.parent_journal,
            "cleanup_paths": self.cleanup_paths,
            "entries": [
                {
                    "target": str(target),
                    "backup": str(backup) if backup is not None else None,
                }
                for target, backup in self.entries.items()
            ],
        }

    @_serialized
    def write_journal(self, status: str) -> None:
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.journal_path, self._journal_data(status))

    @_serialized
    def mark_committed(self) -> None:
        """Mark the journal committed without removing the backup.

        Call this the instant the mutation is durably applied (e.g. the
        registry write has landed) so a subsequent
        :func:`recover_pending_journals` discards the journal instead of
        rolling it back. This is the commit signal; :meth:`discard` is the
        post-commit cleanup that also removes the backup dir and journal
        file and must itself be best-effort — it runs *after* the commit
        point and its failure must never trigger a rollback.
        """
        self.write_journal("committed")

    def committed_on_disk(self) -> bool:
        """Account for a replace that succeeded before its final fsync raised."""
        try:
            return json.loads(self.journal_path.read_text("utf-8")).get("status") == "committed"
        except (OSError, ValueError, AttributeError):
            return False

    @_serialized
    def track_new(self, paths: list[Path]) -> None:
        """Register paths created *after* the snapshot for removal on rollback.

        Some artifacts get their final name only once the mutation runs — the
        PageIndex ``{doc_id}`` blob under ``.ultrakb/files`` is named by indexing,
        which happens after :func:`snapshot_paths`. Rather than eagerly
        snapshotting the whole append-only blob store up front (an ``os.link``
        per existing blob on *every* add — O(total blobs), not O(this doc)),
        the caller invokes this once the new artifacts exist. Each is recorded
        with no backup, so both :meth:`rollback` and a crash-recovery replay
        delete exactly the new paths and nothing else. The active journal is
        rewritten so a crash after the artifacts land but before commit still
        cleans them up. Paths already tracked are ignored; missing paths are a
        no-op (nothing was created).
        """
        changed = False
        for path in paths:
            if path.is_symlink():
                raise ValueError("Mutation targets cannot be symbolic links")
            target = path.resolve()
            if target not in self.entries:
                self.entries[target] = None
                changed = True
        if changed:
            self.write_journal("active")

    @_serialized
    def capture(self, paths: list[Path]) -> None:
        """Extend the same transaction before a publication adds internal metadata."""
        for path in paths:
            if path.is_symlink():
                raise ValueError("Mutation targets cannot be symbolic links")
            target = path.resolve()
            relative = target.relative_to(self.kb_dir)
            if target == self.kb_dir:
                raise ValueError("A mutation cannot replace its knowledge-base root")
            if target in self.entries or any(parent in self.entries for parent in target.parents):
                continue
            if not target.exists():
                self.entries[target] = None
                continue
            backup = self.backup_dir / relative
            if target.is_dir():
                raise ValueError("Additional publication metadata must be a regular file")
            _copy_file_atomic(target, backup, preserve_mode=True)
            self.entries[target] = backup
        self.write_journal("active")

    @_serialized
    def absorb(self, child: MutationSnapshot) -> None:
        """Retain child preimages until the enclosing business operation commits."""
        for target, source in sorted(child.entries.items(), key=lambda item: len(item[0].parts)):
            if target in self.entries or any(parent in self.entries for parent in target.parents):
                continue
            backup = self.backup_dir / "nested" / uuid.uuid4().hex if source else None
            if source is not None and backup is not None:
                backup.parent.mkdir(parents=True, exist_ok=True)
                if source.is_dir():
                    shutil.copytree(source, backup, copy_function=_hardlink_or_copy)
                else:
                    _copy_file_atomic(source, backup, preserve_mode=True)
            # If a later child snapshots a parent directory, fold earlier
            # narrower preimages into that backup rather than overwriting them
            # with an intermediate business state during rollback.
            for nested in [path for path in self.entries if path.is_relative_to(target)]:
                previous = self.entries.pop(nested)
                self.hardlinked_dirs.discard(nested)
                if backup is None:
                    continue
                destination = backup / nested.relative_to(target)
                if destination.is_dir():
                    shutil.rmtree(destination)
                else:
                    destination.unlink(missing_ok=True)
                if previous is not None:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    if previous.is_dir():
                        shutil.copytree(previous, destination, copy_function=_hardlink_or_copy)
                    else:
                        _copy_file_atomic(previous, destination, preserve_mode=True)
            self.entries[target] = backup
        self.write_journal("active")

    @_serialized
    def schedule_cleanup(self, paths: list[Path]) -> None:
        """Retain exact disposable checkpoints until this result is public."""
        for path in paths:
            relative = path.resolve().relative_to(self.kb_dir).as_posix()
            if not relative.startswith(".ultrakb/compile-checkpoints/"):
                raise ValueError("Only compiler checkpoints can be cleaned after publication")
            if relative not in self.cleanup_paths:
                self.cleanup_paths.append(relative)
        self.write_journal("active")

    @_serialized
    def rollback(self) -> None:
        # Persist BEFORE touching live data. If restoration or its later repair
        # marker fails, a future normal acquisition must not retry it implicitly.
        self.write_journal("recovering")
        # Restore children before parents so directory deletes cannot remove
        # paths that still need to be restored from a more specific backup.
        for target, backup in sorted(
            self.entries.items(),
            key=lambda item: len(item[0].parts),
            reverse=True,
        ):
            # A hardlinked dir backup supports an O(touched) inode-diff restore
            # (leave untouched shared-inode files, only touch changed ones) —
            # do NOT rmtree it first, which would discard those shared inodes.
            if target.is_dir() and target in self.hardlinked_dirs:
                if backup is not None and backup.is_dir():
                    _restore_hardlinked_dir(backup, target)
                else:
                    shutil.rmtree(target)  # A failed removal is a failed rollback.
                continue
            # Non-hardlinked (file, or copied dir): unconditional remove + restore.
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink(missing_ok=True)
            if backup is None:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if backup.is_dir():
                shutil.copytree(backup, target)
            else:
                _copy_file_atomic(backup, target, preserve_mode=True)
        self.write_journal("rolled_back")

    def rollback_best_effort(self) -> Exception | None:
        try:
            self.rollback()
        except Exception as exc:
            logger.warning("Mutation rollback failed: %s", exc)
            return exc
        return None

    @_serialized
    def discard(self) -> None:
        # Best-effort post-commit/post-rollback cleanup: callers have already
        # written a terminal status (mark_committed or rollback), so there is
        # nothing to re-write here — doing so would be dead work and would
        # silently downgrade a "rolled_back" journal to "committed" moments
        # before it is deleted.
        shutil.rmtree(self.backup_dir, ignore_errors=True)
        self.journal_path.unlink(missing_ok=True)

    def discard_best_effort(self) -> Exception | None:
        try:
            self.discard()
        except Exception as exc:
            logger.warning("Mutation journal cleanup failed: %s", exc)
            return exc
        return None


def _restore_hardlinked_dir(backup: Path, target: Path) -> None:
    """O(touched) restore for a hardlinked directory backup.

    The backup was built with ``os.link``, so live files the mutation never
    touched still share the backup's inode — leave them. Only files the
    mutation changed need work: new files (no backup counterpart) are removed,
    modified files (atomic temp+replace → new inode) and deleted files are
    restored from the backup's pre-mutation bytes. This avoids recopying the
    whole tree on rollback — the cost that bit ``.ultrakb/files`` (the blob
    store) and large concept/entity trees on every failed add.

    Degrades gracefully to a full copy if the backup isn't actually hardlinked
    (e.g. the EXDEV/EACCES fallback fired at snapshot time): every file then has
    a different inode, so every file is treated as modified and recopied.
    """

    def _file_key(path: Path) -> tuple[int, int]:
        st = path.stat()  # follows symlinks; these trees hold regular files only
        return (st.st_dev, st.st_ino)

    backup_files = {p.relative_to(backup): p for p in backup.rglob("*") if p.is_file()}

    # Pass 1: remove new + modified live regular files; leave untouched ones
    # (they share the backup inode) in place.
    if target.exists():
        for live in list(target.rglob("*")):
            if not live.is_file():
                continue
            counterpart = backup_files.get(live.relative_to(target))
            if counterpart is None or _file_key(live) != _file_key(counterpart):
                live.unlink()

    # Pass 2: restore modified + deleted files from backup.
    for rel, src in backup_files.items():
        dest = target / rel
        if not dest.exists() or _file_key(dest) != _file_key(src):
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)

    # Pass 3: prune directories the mutation created that are now empty.
    if target.exists():
        for d in sorted(
            (p for p in target.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True
        ):
            if not (backup / d.relative_to(target)).exists() and not any(d.iterdir()):
                d.rmdir()


def snapshot_paths(
    kb_dir: Path,
    paths: list[Path],
    *,
    operation: str,
    details: dict | None = None,
    hardlink_dirs: set[Path] | None = None,
) -> MutationSnapshot:
    """Snapshot final KB paths before a mutation starts.

    ``hardlink_dirs`` marks directories whose backup may be hardlinks instead
    of copies (O(1), no per-file byte copy). A directory is only safe to list
    here if every writer into it is either atomic temp+replace (new inode, so
    the hardlink backup keeps the old bytes) or append-only. This is the
    required caller contract for hardlinked dirs; any in-place writer into one
    of those trees would silently corrupt the backup and make rollback a no-op
    for that file.
    """
    kb_dir = kb_dir.resolve()
    hardlink_resolved = {p.resolve() for p in (hardlink_dirs or ())}
    journal_id = uuid.uuid4().hex
    backup_dir = kb_dir / ".ultrakb" / "staging" / f"rollback-{journal_id}"
    backup_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
    snapshot = MutationSnapshot(
        kb_dir=kb_dir,
        backup_dir=backup_dir,
        journal_path=kb_dir / ".ultrakb" / "journal" / f"{journal_id}.json",
        operation=operation,
        details=details or {},
    )
    try:
        for path in paths:
            if path.is_symlink():
                raise ValueError("Mutation targets cannot be symbolic links")
            target = path.resolve()
            rel = target.relative_to(kb_dir)
            if target == kb_dir:
                raise ValueError("A mutation cannot replace its knowledge-base root")
            if target in snapshot.entries:
                continue
            if not target.exists():
                snapshot.entries[target] = None
                continue
            backup = backup_dir / rel
            backup.parent.mkdir(parents=True, exist_ok=True)
            if target.is_dir():
                if any(child.is_symlink() for child in target.rglob("*")):
                    raise ValueError("Mutation directory snapshots require regular files")
                if target in hardlink_resolved:
                    shutil.copytree(target, backup, copy_function=_hardlink_or_copy)
                    snapshot.hardlinked_dirs.add(target)
                else:
                    shutil.copytree(target, backup)
            else:
                _copy_file_atomic(target, backup, preserve_mode=True)
            snapshot.entries[target] = backup
        # The active journal is the recovery signal: once this exists, a future
        # process can restore every recorded target even if the current one exits.
        snapshot.write_journal("active")
    except Exception:
        # Partial snapshot: backup_dir exists on disk but no journal was
        # written. recover_pending_journals only scans journals, so remove the
        # orphan backup here — otherwise it leaks forever with nothing able to
        # reach or clean it.
        shutil.rmtree(backup_dir, ignore_errors=True)
        raise
    return snapshot


@contextmanager
def mutation_scope(
    kb_dir: Path,
    paths: list[Path],
    *,
    operation: str,
    lock_path: Path | None = None,
    delegated_lease: DelegatedWriteLease | None = None,
    hardlink_dirs: set[Path] | None = None,
    checkpoint: bool = False,
    kb_wide: bool = False,
):
    """Commit a protected multi-file change, retaining evidence if rollback fails.

    Single-document rollback failures are isolated to ``.ultrakb/isolated-journals/``
    so they do not lock the whole KB read-only. Only whole-KB metadata corruption
    (or explicit ``kb_wide=True``) writes ``needs-repair.json``.
    """
    from ultrakb.locks import file_write_lock_held

    required_lock = lock_path or kb_dir / ".ultrakb/ingest.lock"
    if not file_write_lock_held(required_lock) and not (
        delegated_lease is not None and delegated_lease.authorizes(required_lock)
    ):
        raise RuntimeError("Mutation requires the knowledge-base write lease")
    snapshot = snapshot_paths(kb_dir, paths, operation=operation, hardlink_dirs=hardlink_dirs)
    try:
        yield snapshot
        snapshot.mark_committed()
    except BaseException:
        if snapshot.committed_on_disk():
            snapshot.discard_best_effort()
            raise
        rollback_err = snapshot.rollback_best_effort()
        if rollback_err is not None:
            if not kb_wide and _is_single_document_operation(kb_dir, operation, snapshot.entries):
                isolate_failed_journal(kb_dir, snapshot, rollback_err)
                raise DocumentRollbackIsolatedError(
                    "Single-document rollback failed and was isolated "
                    f"({snapshot.journal_path.name})"
                ) from rollback_err
            mark_needs_repair(kb_dir, snapshot.journal_path, rollback_err)
            raise RecoveryRequired(f"Knowledge base needs repair: {kb_dir}") from rollback_err
        snapshot.discard_best_effort()
        raise
    snapshot.discard_best_effort()


def _snapshot_from_journal(path: Path, data: dict) -> MutationSnapshot:
    snapshot = MutationSnapshot(
        kb_dir=Path(data["kb_dir"]),
        backup_dir=Path(data["backup_dir"]),
        journal_path=path,
        operation=data.get("operation", "mutation"),
        details=data.get("details") or {},
        publication=data.get("publication"),
        parent_journal=data.get("parent_journal"),
        cleanup_paths=data.get("cleanup_paths", []),
    )
    snapshot.entries = {
        Path(item["target"]): Path(item["backup"]) if item.get("backup") else None
        for item in data.get("entries", [])
    }
    snapshot.attempts = int(data.get("attempts", 0) or 0)
    return snapshot


def _validate_recovery_data(kb_dir: Path, data: dict) -> None:
    """Validate every path and backup before recovery changes any live content."""
    root = kb_dir.resolve()
    if isinstance(data, dict) and data.get("publication") is not None:
        raise ValueError("Filesystem publication journals are unsupported by the main store")
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("Unknown mutation journal format")
    if Path(data["kb_dir"]).resolve() != root:
        raise ValueError("Mutation journal belongs to another knowledge base")
    backup_dir = Path(data["backup_dir"]).resolve()
    staging = root / ".ultrakb" / "staging"
    if not backup_dir.is_relative_to(staging) or backup_dir == staging:
        raise ValueError("Invalid mutation backup directory")
    if data.get("status") not in {"active", "recovering", "committed", "rolled_back"}:
        raise ValueError("Unknown mutation journal status")
    parent = data.get("parent_journal")
    if parent is not None and (
        not isinstance(parent, str)
        or len(parent) != 37
        or not parent.endswith(".json")
        or any(char not in "0123456789abcdef" for char in parent[:-5])
    ):
        raise ValueError("Invalid parent mutation journal")
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise ValueError("Invalid mutation entries")
    for entry in entries:
        target = Path(entry["target"]).resolve()
        if not target.is_relative_to(root) or target == root:
            raise ValueError("Mutation target is outside the knowledge base")
        backup = entry.get("backup")
        if backup is not None:
            source = Path(backup).resolve()
            if not source.is_relative_to(backup_dir) or source == backup_dir:
                raise ValueError("Mutation backup is outside its staging directory")
            if data["status"] in {"active", "recovering"} and not source.exists():
                raise ValueError("Mutation backup is missing; live content was not removed")


def _recovery_order(journal_dir: Path) -> list[Path]:
    journals = sorted(journal_dir.glob("*.json"))
    parents = {}
    for path in journals:
        try:
            data = json.loads(path.read_text("utf-8"))
            parents[path.name] = data.get("parent_journal") if isinstance(data, dict) else None
        except (OSError, ValueError):
            parents[path.name] = None

    def depth(path: Path) -> int:
        seen = {path.name}
        parent = parents[path.name]
        while isinstance(parent, str) and parent in parents and parent not in seen:
            seen.add(parent)
            parent = parents[parent]
        return len(seen)

    # Children restore their immediate preimages first; the outermost journal
    # then restores the operation's original state regardless of UUID order.
    return sorted(journals, key=depth, reverse=True)


def recover_pending_journals(
    kb_dir: Path,
    *,
    repairing: bool = False,
    lock_path: Path | None = None,
    delegated_lease: DelegatedWriteLease | None = None,
) -> list[str]:
    """Rollback active journals left by an interrupted process."""
    if repairing:
        from ultrakb.locks import file_write_lock_held

        if not file_write_lock_held(lock_path or kb_dir / ".ultrakb/ingest.lock"):
            raise RuntimeError("Controlled recovery requires the KB write lease")
    if repair_marker(kb_dir).exists() and not repairing:
        raise RecoveryRequired(f"Knowledge base needs repair: {kb_dir}")
    journal_dir = kb_dir / ".ultrakb" / "journal"
    if not journal_dir.is_dir():
        return []
    messages: list[str] = []
    for journal_path in _recovery_order(journal_dir):
        snapshot: MutationSnapshot | None = None
        try:
            data = json.loads(journal_path.read_text(encoding="utf-8"))
            _validate_recovery_data(kb_dir, data)
            snapshot = _snapshot_from_journal(journal_path, data)
            status = data.get("status", "active")
            if status in {"committed", "rolled_back"}:
                snapshot.discard()
                messages.append(f"Cleaned terminal mutation journal {journal_path.name}.")
                continue
            if status == "recovering" and not repairing:
                raise RecoveryRequired(
                    "Previous restoration did not finish; explicit repair required"
                )
            snapshot.rollback()
            snapshot.discard()
            messages.append(
                f"Rolled back interrupted {snapshot.operation} journal {journal_path.name}."
            )
        except Exception as exc:
            # Never discard evidence or repeatedly retry partial recovery during
            # ordinary operations. All adapters see this durable repair barrier.
            mark_needs_repair(kb_dir, journal_path, exc)
            raise RecoveryRequired(
                f"Knowledge base needs repair: {kb_dir}; "
                f"journal and backups retained ({journal_path.name})"
            ) from exc
    return messages


def publish_staged_tree(staging_dir: Path | None, kb_dir: Path) -> None:
    """Move staged raw/source artifacts into their final KB locations."""
    if staging_dir is None or not staging_dir.exists():
        return
    for rel in ("raw", "wiki/sources"):
        src_root = staging_dir / rel
        if not src_root.exists():
            continue
        for src in src_root.rglob("*"):
            if not src.is_file():
                continue
            _publish_staged_file(src, kb_dir / rel / src.relative_to(src_root))
