"""Explicit bounded reclamation and reference-closed online backups."""

import hashlib
import os
import shutil
import sqlite3
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from ultrakb.lifecycle import creation_lifecycle, read_lifecycle
from ultrakb.locks import _fsync_directory, atomic_write_json, durable_unlink, file_write_lock
from ultrakb.storage.backup_receipts import capture_pending, restore_pending
from ultrakb.storage.backup_state import (
    BackupManifest,
    capture_configuration,
    capture_legacy_docx_templates,
    read_manifest,
    restore_files,
)
from ultrakb.storage.backup_worktree import capture_worktrees, restore_worktrees
from ultrakb.storage.blobs import blob_path
from ultrakb.storage.coordination import storage_stage, try_reclamation
from ultrakb.storage.database import (
    DatabaseIdentity,
    _activate_database,
    database_path,
    open_database,
)
from ultrakb.storage.receipt_store import pending_reclamation_barrier
from ultrakb.storage.wiki_projection import projection_lock


@dataclass(frozen=True)
class CollectionPreview:
    candidate_count: int
    candidate_bytes: int
    protected_count: int
    protected_bytes: int
    has_more: bool
    candidate_trees: int = 0
    protected_trees: int = 0
    blocked_reason: str | None = None
    unregistered_count: int = 0
    unregistered_bytes: int = 0


@dataclass(frozen=True)
class CollectionResult:
    status: str
    deleted_count: int = 0
    deleted_bytes: int = 0
    trees_deleted: int = 0
    tree_rows_deleted: int = 0
    blocked_reason: str | None = None
    unregistered_deleted: int = 0


@dataclass(frozen=True)
class BackupReceipt:
    identity: DatabaseIdentity
    coverage: dict[str, str]


def _limits(max_items, max_bytes):
    if type(max_items) is not int or not 1 <= max_items <= 1000:
        raise ValueError("A collection batch must contain 1 to 1000 candidates")
    if type(max_bytes) is not int or max_bytes < 1:
        raise ValueError("A collection batch must have a positive byte budget")


def _candidates(db, max_items, max_bytes):
    rows = db.connection.execute(
        "SELECT digest, byte_count FROM ukb_blobs b WHERE NOT EXISTS "
        "(SELECT 1 FROM ukb_blob_refs r WHERE r.digest = b.digest) ORDER BY digest LIMIT ?",
        (max_items + 1,),
    ).fetchall()
    selected, total = [], 0
    for digest, byte_count in rows:
        if len(selected) == max_items or total + byte_count > max_bytes:
            break
        selected.append((digest, byte_count))
        total += byte_count
    return selected, len(selected) < len(rows)


def _copy_verified(source: Path, target: Path, digest: str):
    """Copy private backup bytes durably without hard-linking the live CAS."""
    if source.is_symlink() or source.parent.is_symlink():
        raise ValueError("Backup cannot follow Blob symbolic links")
    target.parent.mkdir(parents=True, exist_ok=True)
    hasher = hashlib.sha256()
    with source.open("rb") as reader, target.open("xb") as writer:
        if hasattr(os, "fchmod"):
            os.fchmod(writer.fileno(), source.stat().st_mode & 0o777)
        while chunk := reader.read(1024 * 1024):
            hasher.update(chunk)
            writer.write(chunk)
        writer.flush()
        os.fsync(writer.fileno())
    if hasher.hexdigest() != digest:
        raise ValueError("Backup Blob failed digest verification")


def _verify_snapshot(root: Path, *, expected=None, sealed_archive=False, verify_blobs=True):
    with open_database(
        root, expected=expected, read_only=True, sealed_archive=sealed_archive
    ) as db:
        if db.connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Backup database failed integrity verification")
        if db.connection.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Backup database has broken references")
        refs = db.connection.execute(
            "SELECT DISTINCT b.digest, b.byte_count FROM ukb_blob_refs r "
            "JOIN ukb_blobs b ON b.digest = r.digest ORDER BY b.digest"
        ).fetchall()
        if verify_blobs:
            for digest, byte_count in refs:
                path = blob_path(root, digest)
                hasher = hashlib.sha256()
                size = 0
                with path.open("rb") as reader:
                    while chunk := reader.read(1024 * 1024):
                        hasher.update(chunk)
                        size += len(chunk)
                if size != byte_count or hasher.hexdigest() != digest:
                    raise ValueError("Backup Blob failed reference-closure validation")
        return db.identity, refs


def _prune_snapshot_orphans(connection):
    """An export omits orphan files, so it must also omit their metadata.

    Only a private exported/restored snapshot calls this; the live store and
    all its durable references are unchanged. SQL deletion remains bounded.
    """
    while connection.execute(
        "DELETE FROM ukb_blobs WHERE digest IN (SELECT b.digest FROM ukb_blobs b "
        "WHERE NOT EXISTS (SELECT 1 FROM ukb_blob_refs r WHERE r.digest = b.digest) LIMIT 128)"
    ).rowcount:
        pass


def _publish_directory(temporary: Path, destination: Path):
    # Flush bottom-up, including newly created shard directories, before rename.
    for directory, _, _ in os.walk(temporary, topdown=False):
        _fsync_directory(Path(directory))
    if destination.exists():
        raise FileExistsError(destination)
    os.rename(temporary, destination)
    _fsync_directory(destination.parent)


class Maintenance:
    def __init__(self, root: Path, identity: DatabaseIdentity):
        self.root, self.identity = root.resolve(), identity

    def _discover_orphans(self, max_items, max_bytes, cancelled=None):
        from .physical_orphans import candidates

        # Names/stat metadata discovery may race GC, but keeps this generation
        # stable without taking content, ingest or SQL transaction locks.
        with (
            read_lifecycle(self.root, database_identity=self.identity, cancelled=cancelled),
            open_database(self.root, expected=self.identity, read_only=True) as reader,
        ):
            return candidates(reader, max_items, max_bytes, cancelled=cancelled)

    def preview(self, *, max_items: int = 128, max_bytes: int = 64 * 1024 * 1024, cancelled=None):
        _limits(max_items, max_bytes)
        orphans, orphans_more = self._discover_orphans(max_items, max_bytes, cancelled)
        with (
            storage_stage(self.root, self.identity, read_only=True, cancelled=cancelled) as db,
            file_write_lock(self.root / ".ultrakb/ingest.lock", cancelled=cancelled),
        ):
            from .tree_reclamation import tree_candidates

            if reason := pending_reclamation_barrier(db):
                count, size = db.connection.execute(
                    "SELECT count(*), coalesce(sum(byte_count), 0) FROM ukb_blobs"
                ).fetchone()
                trees = db.connection.execute("SELECT count(*) FROM ukb_tree_builds").fetchone()[0]
                return CollectionPreview(0, 0, count, size, False, 0, trees, reason)
            trees = tree_candidates(db, max_items + 1)
            tree_count = min(len(trees), max_items)
            rows, has_more = _candidates(db, max_items - tree_count, max_bytes)
            from .physical_orphans import recheck as recheck_orphans

            orphans, bounded_more = recheck_orphans(
                db,
                orphans,
                max_items - tree_count - len(rows),
                max_bytes - sum(size for _, size in rows),
            )
            protected_trees = db.connection.execute(
                "SELECT count(*) FROM ukb_tree_builds b WHERE EXISTS "
                "(SELECT 1 FROM ukb_tree_refs r WHERE r.tree_id = b.tree_id) OR EXISTS "
                "(SELECT 1 FROM ukb_index_revisions i WHERE i.tree_id = b.tree_id)"
            ).fetchone()[0]
            protected = db.connection.execute(
                "SELECT count(*), coalesce(sum(byte_count), 0) FROM ukb_blobs b WHERE EXISTS "
                "(SELECT 1 FROM ukb_blob_refs r WHERE r.digest = b.digest)"
            ).fetchone()
            return CollectionPreview(
                len(rows) + len(orphans),
                sum(size for _, size in (*rows, *orphans)),
                protected[0],
                protected[1],
                has_more or orphans_more or bounded_more or len(trees) > max_items,
                tree_count,
                protected_trees,
                unregistered_count=len(orphans),
                unregistered_bytes=sum(size for _, size in orphans),
            )

    def collect(self, *, max_items: int = 128, max_bytes: int = 64 * 1024 * 1024):
        _limits(max_items, max_bytes)
        from .physical_orphans import collect as collect_orphans

        orphans, _ = self._discover_orphans(max_items, max_bytes)
        with try_reclamation(self.root, self.identity) as db:
            if db is None:
                return CollectionResult("busy")
            if reason := pending_reclamation_barrier(db):
                return CollectionResult("blocked", blocked_reason=reason)
            from .tree_reclamation import reclaim_trees

            trees_deleted, tree_rows_deleted = reclaim_trees(db, max_items=max_items)
            # A preview's candidates are deliberately never accepted as deletion authority.
            blob_limit = 0 if tree_rows_deleted and not trees_deleted else max_items - trees_deleted
            rows, _ = _candidates(db, blob_limit, max_bytes)
            deleted_count = deleted_bytes = 0
            for digest, byte_count in rows:
                with db.transaction() as connection:
                    updated = connection.execute(
                        "UPDATE ukb_blobs SET state = 'retiring' WHERE digest = ? AND NOT EXISTS "
                        "(SELECT 1 FROM ukb_blob_refs WHERE digest = ?)",
                        (digest, digest),
                    ).rowcount
                if not updated:
                    continue
                # An interrupted unlink leaves retiring durable; a later batch resumes it.
                durable_unlink(blob_path(self.root, digest), missing_ok=True)
                with db.transaction() as connection:
                    connection.execute(
                        "DELETE FROM ukb_blobs WHERE digest = ? AND state = 'retiring' "
                        "AND NOT EXISTS (SELECT 1 FROM ukb_blob_refs WHERE digest = ?)",
                        (digest, digest),
                    )
                deleted_count += 1
                deleted_bytes += byte_count
            orphan_count, orphan_bytes = collect_orphans(
                db, orphans, blob_limit - deleted_count, max_bytes - deleted_bytes
            )
            return CollectionResult(
                "completed",
                deleted_count + orphan_count,
                deleted_bytes + orphan_bytes,
                trees_deleted,
                tree_rows_deleted,
                unregistered_deleted=orphan_count,
            )

    def backup(self, destination: Path) -> DatabaseIdentity:
        return self.backup_package(destination).identity

    def backup_package(self, destination: Path) -> BackupReceipt:
        with read_lifecycle(self.root, database_identity=self.identity):
            return self._backup(destination)

    def _backup(self, destination: Path) -> BackupReceipt:
        destination = destination.resolve()
        if destination.exists() or destination.is_relative_to(self.root):
            raise ValueError("Backup requires a new directory outside the knowledge base")
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix=".ultrakb-backup-", dir=destination.parent))
        try:
            state = temporary / ".ultrakb"
            state.mkdir()
            files, configuration = capture_configuration(self.root, temporary, _copy_verified)
            # Protection begins before the online snapshot and lasts through Blob copies.
            with storage_stage(self.root, self.identity, read_only=True) as db:
                with (
                    projection_lock(self.root),
                    file_write_lock(self.root / ".ultrakb/ingest.lock"),
                ):
                    snapshot = sqlite3.connect(state / "kb.sqlite", isolation_level=None)
                    try:
                        db.connection.backup(snapshot)
                        snapshot.execute("PRAGMA synchronous = FULL")
                        _prune_snapshot_orphans(snapshot)
                        snapshot.execute("PRAGMA journal_mode = DELETE")
                    finally:
                        snapshot.close()
                    worktrees = capture_worktrees(db, temporary, _copy_verified)
                    packets = capture_pending(self.root, temporary, self.identity, _copy_verified)
                    templates = capture_legacy_docx_templates(db, temporary, _copy_verified)
                _, refs = _verify_snapshot(
                    temporary, expected=self.identity, sealed_archive=True, verify_blobs=False
                )
                for digest, _ in refs:
                    _copy_verified(
                        blob_path(self.root, digest), blob_path(temporary, digest), digest
                    )
                _verify_snapshot(temporary, expected=self.identity, sealed_archive=True)
                manifest = BackupManifest(
                    kb_id=self.identity.kb_id,
                    generation=self.identity.generation,
                    referenced_blobs=len(refs),
                    files=(*files, *templates),
                    worktrees=worktrees,
                    pending_receipts=packets,
                    coverage={
                        "committed_database": "complete",
                        "referenced_blobs": "complete",
                        "configuration": configuration,
                        "inherited_configuration": "external",
                        "worktree": "complete",
                        "external_receipts": "partial"
                        if any(packet.state == "unresolved" for packet in packets)
                        else "complete",
                    },
                )
                atomic_write_json(temporary / "backup.json", manifest.model_dump(mode="json"))
                with database_path(temporary).open("rb") as handle:
                    os.fsync(handle.fileno())
            _publish_directory(temporary, destination)
            return BackupReceipt(self.identity, dict(manifest.coverage))
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)

    @staticmethod
    def restore(backup: Path, destination: Path) -> DatabaseIdentity:
        return Maintenance.restore_package(backup, destination).identity

    @staticmethod
    def restore_package(backup: Path, destination: Path) -> BackupReceipt:
        with creation_lifecycle(destination):
            return Maintenance._restore(backup, destination)

    @staticmethod
    def _restore(backup: Path, destination: Path) -> BackupReceipt:
        identity, refs = _verify_snapshot(backup, sealed_archive=True)
        manifest = read_manifest(backup, identity)
        if manifest.referenced_blobs != len(refs):
            raise ValueError("Backup manifest has different referenced Blob coverage")
        destination = destination.resolve()
        if destination.exists():
            raise FileExistsError(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix=".ultrakb-restore-", dir=destination.parent))
        try:
            (temporary / ".ultrakb").mkdir()
            with open_database(
                backup, expected=identity, read_only=True, sealed_archive=True
            ) as db:
                needs_upgrade = db.needs_upgrade
                snapshot = sqlite3.connect(database_path(temporary), isolation_level=None)
                try:
                    db.connection.backup(snapshot)
                    snapshot.execute("PRAGMA synchronous = FULL")
                    _prune_snapshot_orphans(snapshot)
                finally:
                    snapshot.close()
            _activate_database(temporary, identity, allow_predecessor=needs_upgrade)
            for digest, _ in refs:
                _copy_verified(blob_path(backup, digest), blob_path(temporary, digest), digest)
            restore_files(backup, temporary, manifest, _copy_verified)
            if needs_upgrade:
                from .upgrade import migrate_database

                migrate_database(temporary, expected=identity)
            restore_worktrees(backup, temporary, identity, manifest)
            receipts = restore_pending(backup, temporary, identity, manifest, _copy_verified)
            with open_database(temporary, expected=identity) as db:
                from .restore_state import interrupt_work, rebind_imports

                interrupt_work(db)
                generation = uuid.uuid4().hex
                rebind_imports(db, generation)
                with db.transaction() as connection:
                    connection.execute("UPDATE ukb_meta SET generation = ?", (generation,))
            restored = DatabaseIdentity(identity.kb_id, generation)
            _verify_snapshot(temporary, expected=restored)
            with database_path(temporary).open("rb") as handle:
                os.fsync(handle.fileno())
            _publish_directory(temporary, destination)
            return BackupReceipt(restored, {**manifest.coverage, "external_receipts": receipts})
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)
