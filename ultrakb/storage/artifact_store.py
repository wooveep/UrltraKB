"""Accept immutable generated files before independently synchronizing their copies."""

import hashlib
import sqlite3
from dataclasses import dataclass
from dataclasses import replace as with_changes
from uuid import uuid4

from pydantic import TypeAdapter

from ultrakb.file_state import file_versions
from ultrakb.locks import (
    LockCancelled,
    atomic_write_bytes,
    file_write_lock,
    sync_file_and_parents,
)
from ultrakb.mutation import RecoveryRequired
from ultrakb.source_records import RecordId

from .artifact_schema import LEGACY_DOCUMENT_GROUPS
from .blobs import put_blob, read_bytes, retain_blob
from .coordination import storage_stage
from .execution_store import now, require_active_execution
from .wiki_paths import page_after, wiki_path


def artifact_path(value):
    wiki_path(value)
    if len(value.encode()) > 63 * 1024:
        raise ValueError("Artifact paths exceed the storage item limit")
    if not value.startswith("output/") and value != ".claude-plugin/marketplace.json":
        raise ValueError("Artifacts require output/ files or the application marketplace manifest")
    return value


def _epoch(value):
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("Artifact epochs require a nonnegative bounded integer")


def _request(path, payload, expected_epoch, execution_id, evidence_publication_id):
    artifact_path(path)
    _epoch(expected_epoch)
    if (payload is not None and not isinstance(payload, bytes)) or len(path.encode()) > 63 * 1024:
        raise ValueError("Artifacts require immutable bytes and a bounded logical name")
    for identity in (execution_id, evidence_publication_id):
        TypeAdapter(RecordId).validate_python(identity)
    return (
        path,
        hashlib.sha256(payload if payload is not None else b"").hexdigest(),
        expected_epoch,
        execution_id,
        evidence_publication_id,
        "delete" if payload is None else "write",
    )


@dataclass(frozen=True)
class ArtifactRevision:
    status: str
    revision_id: str
    path: str
    digest: str
    epoch: int | None
    operation: str = "write"


@dataclass(frozen=True)
class ArtifactProjection:
    status: str
    revision_id: str | None
    error_code: str | None = None


@dataclass(frozen=True)
class ArtifactEntry:
    path: str
    revision_id: str
    digest: str
    byte_count: int


@dataclass(frozen=True)
class ArtifactFiles:
    files: tuple[ArtifactEntry, ...]
    next_after: str | None
    epoch: int


class ArtifactStore:
    def __init__(self, root, identity):
        self.root, self.identity = root.resolve(), identity

    def epoch(self):
        with storage_stage(self.root, self.identity, read_only=True) as db:
            return self._current(db)

    @staticmethod
    def _current(db):
        row = db.connection.execute(
            "SELECT epoch FROM ukb_artifact_state WHERE slot = 1"
        ).fetchone()
        if row is None:
            raise RecoveryRequired("Artifact state is unavailable")
        return row[0]

    def _selected_epoch(self, db, epoch):
        current = self._current(db)
        if epoch is None or epoch == current:
            return current
        if epoch > current:
            raise ValueError("Artifact epoch has not been accepted")
        if db.needs_upgrade:
            group = db.connection.execute(
                LEGACY_DOCUMENT_GROUPS + " AND word.epoch = ?", (epoch,)
            ).fetchone()
            if group is not None:
                raise ValueError("Artifact epoch falls within an atomic group")
        else:
            group = db.connection.execute(
                "SELECT last_epoch FROM ukb_artifact_epoch_groups WHERE first_epoch <= ? "
                "ORDER BY first_epoch DESC LIMIT 1",
                (epoch,),
            ).fetchone()
            if group is not None and epoch < group[0]:
                raise ValueError("Artifact epoch falls within an atomic group")
        return epoch

    @staticmethod
    def _path_available(db, path):
        # The ingest lease excludes other head writers. These indexed reads run
        # before BEGIN, without scanning unrelated names or holding a SQL writer.
        parent = path.rpartition("/")[0]
        while parent:
            if db.connection.execute(
                "SELECT 1 FROM ukb_artifact_heads h JOIN ukb_artifact_revisions r "
                "ON r.revision_id = h.revision_id WHERE h.path = ? AND r.operation = 'write'",
                (parent,),
            ).fetchone():
                return False
            parent = parent.rpartition("/")[0]
        return (
            db.connection.execute(
                "SELECT 1 FROM ukb_artifact_heads h JOIN ukb_artifact_revisions r "
                "ON r.revision_id = h.revision_id WHERE h.path >= ? AND h.path < ? "
                "AND r.operation = 'write' LIMIT 1",
                (path + "/", path + "0"),
            ).fetchone()
            is None
        )

    def read(self, path, *, epoch=None, revision_id=None, accepted_only=False):
        artifact_path(path)
        if epoch is not None and revision_id is not None:
            raise ValueError("Select an artifact epoch or an exact revision")
        if revision_id is not None:
            TypeAdapter(RecordId).validate_python(revision_id)
        if epoch is not None:
            _epoch(epoch)
        with storage_stage(self.root, self.identity, read_only=True) as db:
            selected = self._entry(
                db, path, epoch=epoch, revision_id=revision_id, accepted_only=accepted_only
            )
            return read_bytes(db, selected.digest)

    def entry(self, path, *, epoch=None):
        artifact_path(path)
        if epoch is not None:
            _epoch(epoch)
        with storage_stage(self.root, self.identity, read_only=True) as db:
            return self._entry(db, path, epoch=epoch)

    def tracks(self, path, *, epoch=None) -> bool:
        """Whether the store owns this name, including a committed deletion."""
        artifact_path(path)
        if epoch is not None:
            _epoch(epoch)
        with storage_stage(self.root, self.identity, read_only=True) as db:
            try:
                self._entry(db, path, epoch=epoch, include_deleted=True)
            except FileNotFoundError:
                return False
        return True

    def _entry(
        self, db, path, *, epoch, revision_id=None, accepted_only=False, include_deleted=False
    ):
        if revision_id is not None:
            row = db.connection.execute(
                "SELECT path, revision_id, digest, byte_count, operation "
                "FROM ukb_artifact_revisions "
                "WHERE revision_id = ? AND path = ? AND (NOT ? OR state = 'accepted')",
                (revision_id, path, accepted_only),
            ).fetchone()
        else:
            row = db.connection.execute(
                "SELECT path, revision_id, digest, byte_count, operation "
                "FROM ukb_artifact_revisions "
                "WHERE path = ? AND state = 'accepted' AND epoch <= ? "
                "ORDER BY epoch DESC LIMIT 1",
                (path, self._selected_epoch(db, epoch)),
            ).fetchone()
        if row is None or (row[4] == "delete" and not include_deleted):
            raise FileNotFoundError(path)
        return ArtifactEntry(*row[:4])

    def files(self, *, prefix="output/", epoch=None, after=None, limit=63):
        if prefix != "output/":
            if not prefix.endswith("/"):
                raise ValueError("Select an artifact directory prefix")
            artifact_path(prefix[:-1])
        if type(limit) is not int or not 1 <= limit <= 128:
            raise ValueError("Artifact page size must be between 1 and 128")
        lower, exclusive = page_after(prefix, after)
        if epoch is not None:
            _epoch(epoch)
        with storage_stage(self.root, self.identity, read_only=True) as db:
            selected = self._selected_epoch(db, epoch)
            # Limit candidate names first. Newly accepted names may have no
            # version in this snapshot; they still advance the bounded cursor.
            rows = db.connection.execute(
                "SELECT h.path, r.revision_id, r.digest, r.byte_count, r.operation "
                "FROM ukb_artifact_heads h LEFT JOIN ukb_artifact_revisions r "
                "ON r.revision_id = (SELECT revision_id FROM ukb_artifact_revisions v "
                "WHERE v.path = h.path AND v.state = 'accepted' AND v.epoch <= ? "
                "ORDER BY v.epoch DESC LIMIT 1) "
                "WHERE h.path >= ? AND h.path < ? AND h.path > ? "
                "ORDER BY h.path LIMIT ?",
                (selected, lower, prefix[:-1] + "0", exclusive, limit + 1),
            ).fetchall()
            return ArtifactFiles(
                tuple(
                    ArtifactEntry(*row[:4])
                    for row in rows[:limit]
                    if row[1] is not None and row[4] == "write"
                ),
                rows[limit - 1][0] if len(rows) > limit else None,
                selected,
            )

    @staticmethod
    def _committed(db, revision_id, fingerprint):
        row = db.connection.execute(
            "SELECT state, revision_id, path, digest, epoch, expected_epoch, execution_id, "
            "evidence_publication_id, operation FROM ukb_artifact_revisions WHERE revision_id = ?",
            (revision_id,),
        ).fetchone()
        if row is None:
            return None
        if (row[2], row[3], *row[5:]) != fingerprint:
            raise ValueError("Artifact operation identity does not match its original request")
        return ArtifactRevision(
            ("deleted" if row[8] == "delete" else "saved") if row[0] == "accepted" else "conflict",
            *row[1:5],
            operation=row[8],
        )

    def committed_write(
        self, revision_id, *, path, payload, expected_epoch, execution_id, evidence_publication_id
    ):
        TypeAdapter(RecordId).validate_python(revision_id)
        fingerprint = _request(path, payload, expected_epoch, execution_id, evidence_publication_id)
        with storage_stage(self.root, self.identity, read_only=True) as db:
            return self._committed(db, revision_id, fingerprint)

    def resumed_write(
        self,
        revision_id,
        *,
        model_budget_id,
        path,
        payload,
        expected_epoch,
        evidence_publication_id,
    ):
        """Confirm a reserved generator write across executions of one retained budget."""
        TypeAdapter(RecordId).validate_python(revision_id)
        TypeAdapter(RecordId).validate_python(model_budget_id)
        with storage_stage(self.root, self.identity, read_only=True) as db:
            row = db.connection.execute(
                "SELECT r.execution_id, e.model_budget_id FROM ukb_artifact_revisions r "
                "JOIN ukb_executions e ON e.execution_id = r.execution_id "
                "WHERE r.revision_id = ?",
                (revision_id,),
            ).fetchone()
            if row is None:
                return None
            if row[1] != model_budget_id:
                raise ValueError("Generator write belongs to another model budget")
            fingerprint = _request(path, payload, expected_epoch, row[0], evidence_publication_id)
            return self._committed(db, revision_id, fingerprint)

    def save(
        self,
        path,
        payload,
        *,
        expected_epoch,
        execution_id,
        evidence_publication_id,
        check_cancelled=lambda: None,
        revision_id=None,
    ):
        fingerprint = _request(path, payload, expected_epoch, execution_id, evidence_publication_id)
        if expected_epoch == 2**63 - 1:
            raise ValueError("Artifact epoch cannot advance past the storage range")
        revision_id = uuid4().hex if revision_id is None else revision_id
        timestamp = now()
        TypeAdapter(RecordId).validate_python(revision_id)

        def cancelled():
            check_cancelled()
            return False

        with storage_stage(self.root, self.identity) as db:
            committed = self._committed(db, revision_id, fingerprint)
            if committed is not None:
                return committed
            require_active_execution(db.connection, self.identity, execution_id)
            content = put_blob(db, b"" if payload is None else payload)
            with file_write_lock(self.root / ".ultrakb/ingest.lock", cancelled=cancelled):
                available = self._path_available(db, path)
                with db.transaction() as connection:
                    return self._accept(
                        db,
                        connection,
                        revision_id,
                        fingerprint,
                        content,
                        timestamp,
                        available=available,
                        check_cancelled=check_cancelled,
                    )

    def save_group(
        self,
        files: dict[str, bytes | None],
        *,
        replace: bool,
        execution_id: str,
        evidence_publication_id: str,
        check_cancelled=lambda: None,
    ) -> tuple[ArtifactRevision, ...]:
        """Publish a small related set of files in one transaction and under one write lock."""
        if not files:
            raise ValueError("An artifact group requires files")
        paths = {artifact_path(path): payload for path, payload in files.items()}
        if any(path.startswith(other + "/") for path in paths for other in paths):
            raise ValueError("Artifact group distinguishes files from directories")

        def cancelled():
            check_cancelled()
            return False

        lock = self.root / ".ultrakb/ingest.lock"
        with storage_stage(self.root, self.identity, cancelled=cancelled) as db:
            require_active_execution(db.connection, self.identity, execution_id)
            contents = {
                path: put_blob(db, b"" if payload is None else payload)
                for path, payload in paths.items()
            }
            with file_write_lock(lock, cancelled=cancelled):
                legacy_baselines = {}
                has_delete_target = False
                for path, payload in paths.items():
                    if not self._path_available(db, path):
                        raise FileExistsError(path)
                    target = self.root / path
                    if any(
                        part.is_symlink() for part in (target, *target.parents) if part != self.root
                    ):
                        raise FileExistsError(path)
                    head = db.connection.execute(
                        "SELECT operation FROM ukb_artifact_heads h "
                        "JOIN ukb_artifact_revisions r ON r.revision_id = h.revision_id "
                        "WHERE h.path = ?",
                        (path,),
                    ).fetchone()
                    if target.is_dir() or (not replace and (target.exists() or head == ("write",))):
                        raise FileExistsError(path)
                    if payload is None and (
                        head == ("write",) or (head is None and target.is_file())
                    ):
                        has_delete_target = True
                    if head is None and target.is_file():
                        legacy_baselines[path] = put_blob(db, target.read_bytes())
                if not has_delete_target and all(payload is None for payload in paths.values()):
                    raise FileNotFoundError(next(iter(paths)))

                epoch = self._current(db)
                if epoch + len(paths) >= 2**63:
                    raise ValueError("Artifact epoch cannot advance past the storage range")
                requests = {
                    path: _request(
                        path, payload, epoch + offset, execution_id, evidence_publication_id
                    )
                    for offset, (path, payload) in enumerate(paths.items())
                }
                revisions = []
                timestamp = now()
                group_epoch = epoch + len(paths)
                with db.transaction() as connection:
                    for path, fingerprint in requests.items():
                        revision = self._accept(
                            db,
                            connection,
                            uuid4().hex,
                            fingerprint,
                            contents[path],
                            timestamp,
                            available=True,
                            check_cancelled=check_cancelled,
                        )
                        if revision.status not in ("saved", "deleted"):
                            raise RecoveryRequired("Artifact group changed during publication")
                        if path in legacy_baselines:
                            baseline = legacy_baselines[path]
                            retain_blob(
                                connection,
                                "artifact-revision",
                                revision.revision_id,
                                "projection-baseline",
                                baseline,
                            )
                            connection.execute(
                                "UPDATE ukb_artifact_heads SET applied_digest = ? WHERE path = ?",
                                (baseline.digest, path),
                            )
                        revisions.append(with_changes(revision, epoch=group_epoch))
                    if len(paths) > 1:
                        connection.execute(
                            "INSERT INTO ukb_artifact_epoch_groups VALUES (?, ?)",
                            (epoch + 1, group_epoch),
                        )
                    check_cancelled()
                return tuple(revisions)

    def _accept(
        self,
        db,
        connection,
        revision_id,
        fingerprint,
        content,
        timestamp,
        *,
        available,
        check_cancelled,
    ):
        path, _, expected_epoch, execution_id, evidence_publication_id, operation = fingerprint
        committed = self._committed(db, revision_id, fingerprint)
        if committed is not None:
            return committed
        require_active_execution(connection, self.identity, execution_id)
        check_cancelled()
        current = self._current(db)
        accepted = current == expected_epoch and available
        epoch = current + 1 if accepted else None
        connection.execute(
            "INSERT INTO ukb_artifact_revisions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                revision_id,
                path,
                content.digest,
                content.byte_count,
                execution_id,
                evidence_publication_id,
                expected_epoch,
                "accepted" if accepted else "conflict",
                epoch,
                timestamp,
                operation,
            ),
        )
        retain_blob(connection, "artifact-revision", revision_id, "content", content)
        if accepted:
            connection.execute("UPDATE ukb_artifact_state SET epoch = ? WHERE slot = 1", (epoch,))
            connection.execute(
                "INSERT INTO ukb_artifact_heads(path, revision_id, applied_digest) "
                "VALUES (?, ?, NULL) ON CONFLICT(path) "
                "DO UPDATE SET revision_id = excluded.revision_id",
                (path, revision_id),
            )
        return ArtifactRevision(
            ("deleted" if operation == "delete" else "saved") if accepted else "conflict",
            revision_id,
            path,
            content.digest,
            epoch,
            operation,
        )

    def sync(self, path, *, revision_id=None, check_cancelled=lambda: None):
        artifact_path(path)
        if revision_id is not None:
            TypeAdapter(RecordId).validate_python(revision_id)

        def cancelled():
            check_cancelled()
            return False

        try:
            with (
                storage_stage(self.root, self.identity) as db,
                file_write_lock(self.root / ".ultrakb/ingest.lock", cancelled=cancelled),
            ):
                row = db.connection.execute(
                    "SELECT r.revision_id, r.digest, h.applied_digest, h.pending_revision_id, "
                    "h.pending_base_digest, pending.digest, r.operation, pending.operation "
                    "FROM ukb_artifact_heads h "
                    "JOIN ukb_artifact_revisions r ON r.revision_id = h.revision_id "
                    "LEFT JOIN ukb_artifact_revisions pending "
                    "ON pending.revision_id = h.pending_revision_id AND pending.path = h.path "
                    "WHERE h.path = ?",
                    (path,),
                ).fetchone()
                if row is None:
                    raise FileNotFoundError(path)
                if revision_id is not None and revision_id != row[0]:
                    return ArtifactProjection("superseded", revision_id)
                revision_id = row[0]
                target = self.root / path
                if any(
                    part.is_symlink() for part in (target, *target.parents) if part != self.root
                ):
                    return ArtifactProjection("changed", revision_id, "artifact_symlink")
                if target.is_dir():
                    return ArtifactProjection("changed", revision_id, "artifact_is_directory")
                actual = file_versions(self.root, [target]).get(path)
                desired = None if row[6] == "delete" else row[1]
                allowed = {desired, row[2]}
                if row[3] is not None:
                    if row[5] is None:
                        raise RecoveryRequired("Artifact projection activation is invalid")
                    allowed.update((row[4], None if row[7] == "delete" else row[5]))
                if actual not in allowed:
                    return ArtifactProjection("changed", revision_id, "external_artifact_changed")
                check_cancelled()
                # Retain both the validated physical baseline and the target that
                # may replace it. A newer master head preserves these until a
                # durable copy receipt, including a crash before replacement.
                with db.transaction() as connection:
                    if (
                        connection.execute(
                            "UPDATE ukb_artifact_heads SET pending_revision_id = ?, "
                            "pending_base_digest = ? WHERE path = ? AND revision_id = ?",
                            (revision_id, actual, path, revision_id),
                        ).rowcount
                        != 1
                    ):
                        raise RecoveryRequired("Artifact target changed before activation")
                if actual != desired:
                    if desired is None:
                        target.unlink(missing_ok=True)
                    else:
                        atomic_write_bytes(target, read_bytes(db, desired))
                sync_file_and_parents(target, ancestor=self.root)
                with db.transaction() as connection:
                    if (
                        connection.execute(
                            "UPDATE ukb_artifact_heads SET applied_digest = ?, "
                            "pending_revision_id = NULL, pending_base_digest = NULL "
                            "WHERE path = ? AND revision_id = ? AND pending_revision_id = ?",
                            (desired, path, revision_id, revision_id),
                        ).rowcount
                        != 1
                    ):
                        raise RecoveryRequired("Artifact activation changed before confirmation")
                return ArtifactProjection("applied", revision_id)
        except (OSError, sqlite3.Error, LockCancelled) as error:
            return ArtifactProjection("pending", revision_id, type(error).__name__)
