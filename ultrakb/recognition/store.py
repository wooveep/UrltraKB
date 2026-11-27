"""Durable recognition ownership and immutable manifests in native SQLite/CAS."""

import hashlib
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from uuid import uuid4

from ultrakb.storage.blobs import put_blob, read_bytes, retain_blob
from ultrakb.storage.catalog_store import CatalogConflict
from ultrakb.storage.coordination import storage_stage

from .models import FrozenRecognition, PreparedRecognition
from .policy import digest


class RecognitionBusy(RuntimeError):
    """The outer user round has not made its new result publicly readable."""


_OWNER: ContextVar["RecognitionOwner | None"] = ContextVar("recognition_owner", default=None)


def active_owner():
    return _OWNER.get()


@dataclass(frozen=True)
class RecognitionOwner:
    scope_id: str
    token: str = field(repr=False)
    generation: str


@contextmanager
def owner_context(root, owner):
    if owner is None:
        yield
        return
    from ultrakb.storage.database import open_database

    with open_database(root, read_only=True) as db:
        require_owner(db.connection, db.identity, owner)
    token = _OWNER.set(owner)
    try:
        yield
    finally:
        _OWNER.reset(token)


def require_owner(connection, identity, owner):
    row = connection.execute(
        "SELECT generation, owner_hash, state FROM ukb_recognition_scopes WHERE scope_id = ?",
        (owner.scope_id,),
    ).fetchone()
    if row != (identity.generation, hashlib.sha256(owner.token.encode()).hexdigest(), "active"):
        raise RecognitionBusy("Recognition ownership ended or belongs to another generation")


class RecognitionStore:
    def __init__(self, root, identity):
        self.root, self.identity = root, identity

    @contextmanager
    def scope(self, operation_id, *, resume=False):
        from ultrakb.locks import _Lease, file_lock_held

        if parent := active_owner():
            with storage_stage(self.root, self.identity, read_only=True) as db:
                require_owner(db.connection, self.identity, parent)
            yield parent
            return

        path = (
            self.root
            / ".ultrakb/locks"
            / ("recognition-" + hashlib.sha256(operation_id.encode()).hexdigest() + ".lock")
        )
        lease = _Lease(path, True)
        if file_lock_held(path) or not lease.try_acquire():
            raise RecognitionBusy("This recognition round is still active")
        try:
            from .recovery import reconcile

            reconcile(self, operation_id=operation_id, locked=True)
            with self._owned_scope(operation_id, resume=resume) as owner:
                yield owner
        finally:
            lease.release()

    @contextmanager
    def _owned_scope(self, operation_id, *, resume):
        owner = RecognitionOwner(uuid4().hex, uuid4().hex, self.identity.generation)
        with storage_stage(self.root, self.identity) as db, db.transaction() as connection:
            previous = connection.execute(
                "SELECT state,scope_id FROM ukb_recognition_scopes WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            if previous is not None:
                if not resume or previous[0] == "active":
                    raise RecognitionBusy("This round already exists; explicitly resume it")
                from .claims import require_scope_available

                require_scope_available(connection, previous[1])
                owner = RecognitionOwner(previous[1], owner.token, owner.generation)
                connection.execute(
                    "UPDATE ukb_recognition_scopes SET owner_hash=?,state='active' "
                    "WHERE scope_id=?",
                    (hashlib.sha256(owner.token.encode()).hexdigest(), owner.scope_id),
                )
            else:
                connection.execute(
                    "INSERT INTO ukb_recognition_scopes VALUES (?, ?, ?, ?, 'active')",
                    (
                        owner.scope_id,
                        operation_id,
                        owner.generation,
                        hashlib.sha256(owner.token.encode()).hexdigest(),
                    ),
                )
        token = _OWNER.set(owner)
        execution_state = "completed"
        try:
            yield owner
        except BaseException:
            execution_state = "failed"
            raise
        finally:
            try:
                with storage_stage(self.root, self.identity, read_only=True) as db:
                    require_owner(db.connection, self.identity, owner)
                    owned = db.connection.execute(
                        "SELECT DISTINCT e.execution_id FROM ukb_executions e "
                        "JOIN ukb_recognition_runs r ON r.execution_id=e.execution_id "
                        "WHERE r.scope_id=? AND r.owns_execution=1 AND e.state='started'",
                        (owner.scope_id,),
                    ).fetchall()
                from ultrakb.storage.execution_store import ExecutionStore

                for (execution_id,) in owned:
                    ExecutionStore(self.root, self.identity).finish(
                        execution_id,
                        state=execution_state,
                        work_settled=True,
                    )
                with storage_stage(self.root, self.identity) as db, db.transaction() as connection:
                    require_owner(connection, self.identity, owner)
                    connection.execute(
                        "UPDATE ukb_recognition_scopes SET state = 'closed' WHERE scope_id = ?",
                        (owner.scope_id,),
                    )
                    from .visibility import expose_scope

                    expose_scope(connection, owner.scope_id)
            finally:
                _OWNER.reset(token)

    def existing(self, operation_id, payload):
        with storage_stage(self.root, self.identity, read_only=True) as db:
            row = db.connection.execute(
                "SELECT request_id, payload_digest, manifest_digest "
                "FROM ukb_recognition_requests WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            if row is None:
                return None
            if row[1] != hashlib.sha256(payload).hexdigest():
                raise CatalogConflict("This recognition operation accepted different inputs")
            return row[0], row[2]

    def request(
        self,
        operation_id,
        revision_id,
        payload,
        owner,
        *,
        expected_source_generation=None,
        expected_unit_generation=None,
    ):
        with storage_stage(self.root, self.identity) as db:
            content = put_blob(db, payload)
            with db.transaction() as connection:
                require_owner(connection, self.identity, owner)
                if not connection.execute(
                    "SELECT 1 FROM ukb_source_revisions WHERE revision_id = ? AND state = 'ready'",
                    (revision_id,),
                ).fetchone():
                    raise KeyError(revision_id)
                request_id = uuid4().hex
                source = connection.execute(
                    "SELECT s.generation, s.state FROM ukb_sources s "
                    "JOIN ukb_source_revisions r ON r.source_id=s.source_id "
                    "WHERE r.revision_id=?",
                    (revision_id,),
                ).fetchone()
                if source is None or source[1] != "active":
                    raise CatalogConflict("The source was removed before recognition")
                if not connection.execute(
                    "SELECT 1 FROM ukb_source_revisions r WHERE r.revision_id=? AND "
                    "r.state='ready' "
                    "AND r.ordinal=(SELECT max(n.ordinal) FROM ukb_source_revisions n "
                    "WHERE n.source_id=r.source_id AND n.state='ready')",
                    (revision_id,),
                ).fetchone():
                    raise CatalogConflict("Recognition requires the current original revision")
                if (
                    expected_source_generation is not None
                    and source[0] != expected_source_generation
                ):
                    raise CatalogConflict("The source changed after recognition preview")
                unit = connection.execute(
                    "SELECT u.generation, u.target_revision_id FROM ukb_import_units u "
                    "JOIN ukb_source_revisions r ON r.source_id=u.source_id "
                    "WHERE r.revision_id=? AND u.unit_key='body'",
                    (revision_id,),
                ).fetchone()
                if (
                    expected_unit_generation is not None
                    and (unit[0] if unit else 0) != expected_unit_generation
                ):
                    raise CatalogConflict("The processing unit changed after recognition preview")
                connection.execute(
                    "INSERT INTO ukb_recognition_requests "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)",
                    (
                        request_id,
                        operation_id,
                        revision_id,
                        owner.scope_id,
                        content.digest,
                        source[0],
                        unit[0] if unit else 0,
                        unit[1] if unit else None,
                    ),
                )
                retain_blob(connection, "recognition-request", request_id, "input", content)
                return request_id

    def asset(self, request_id, payload, media_type, owner):
        from .models import Asset

        with storage_stage(self.root, self.identity) as db:
            content = put_blob(db, payload)
            with db.transaction() as connection:
                self.require_request(connection, request_id, owner, mutable=True)
                retain_blob(
                    connection,
                    "recognition-request",
                    request_id,
                    "asset:" + content.digest,
                    content,
                )
                connection.execute(
                    "INSERT INTO ukb_recognition_assets VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(request_id,digest) DO NOTHING",
                    (request_id, content.digest, media_type, content.byte_count),
                )
            return Asset(
                digest=content.digest, byte_count=content.byte_count, media_type=media_type
            )

    def require_request(
        self, connection, request_id, owner, *, mutable=False, require_execution=True
    ):
        require_owner(connection, self.identity, owner)
        row = connection.execute(
            "SELECT manifest_digest FROM ukb_recognition_requests q WHERE request_id=? "
            "AND (scope_id=? OR EXISTS (SELECT 1 FROM ukb_recognition_request_claims c "
            "WHERE c.request_id=q.request_id AND c.scope_id=?))",
            (request_id, owner.scope_id, owner.scope_id),
        ).fetchone()
        if row is None:
            raise RecognitionBusy("The request is not owned by this round")
        from ultrakb.storage.execution_store import require_active_execution

        execution = connection.execute(
            "SELECT execution_id FROM ukb_recognition_runs WHERE request_id=? AND scope_id=? "
            "ORDER BY rowid DESC LIMIT 1",
            (request_id, owner.scope_id),
        ).fetchone()
        if execution is not None and require_execution:
            require_active_execution(connection, self.identity, execution[0])
        if not connection.execute(
            "SELECT 1 FROM ukb_recognition_requests q JOIN ukb_source_revisions r "
            "ON r.revision_id=q.source_revision_id JOIN ukb_sources s ON s.source_id=r.source_id "
            "WHERE q.request_id=? AND s.state='active' AND (s.generation=q.source_generation "
            "OR (s.generation=q.source_generation+1 AND q.unit_revision_id IS NOT NULL "
            "AND EXISTS (SELECT 1 FROM ukb_import_units u WHERE u.source_id=s.source_id "
            "AND u.target_revision_id=q.unit_revision_id)))",
            (request_id,),
        ).fetchone():
            raise CatalogConflict("The original source changed during recognition")
        if mutable and row[0] is not None:
            raise ValueError("A frozen recognition request cannot accept additional content")

    def read_input(self, request_id, asset_digest, owner):
        with storage_stage(self.root, self.identity, read_only=True) as db:
            self.require_request(db.connection, request_id, owner)
            if not db.connection.execute(
                "SELECT 1 FROM ukb_blob_refs WHERE owner_kind='recognition-request' "
                "AND owner_id=? AND slot=? AND digest=?",
                (request_id, "asset:" + asset_digest, asset_digest),
            ).fetchone():
                raise KeyError(asset_digest)
            return read_bytes(db, asset_digest)

    def assets(self, request_id, owner):
        from .models import Asset

        with storage_stage(self.root, self.identity, read_only=True) as db:
            self.require_request(db.connection, request_id, owner)
            return tuple(
                Asset(digest=digest, media_type=media, byte_count=size)
                for digest, media, size in db.connection.execute(
                    "SELECT digest,media_type,byte_count FROM ukb_recognition_assets "
                    "WHERE request_id=? ORDER BY digest",
                    (request_id,),
                )
            )

    def freeze(self, frozen, owner):
        frozen = FrozenRecognition.model_validate_json(frozen.model_dump_json())
        with storage_stage(self.root, self.identity) as db:
            content = put_blob(db, frozen.model_dump_json().encode())
            with db.transaction() as connection:
                self.require_request(connection, frozen.request_id, owner, mutable=True)
                connection.execute(
                    "UPDATE ukb_recognition_requests SET manifest_digest = ? WHERE request_id = ?",
                    (content.digest, frozen.request_id),
                )
                retain_blob(connection, "recognition-request", frozen.request_id, "frozen", content)
            return PreparedRecognition(
                request_id=frozen.request_id, manifest_digest=content.digest, gate=frozen.gate
            )

    def read(self, request_id, *, owner=None):
        from .recovery import reconcile

        reconcile(self)
        with storage_stage(self.root, self.identity, read_only=True) as db:
            row = db.connection.execute(
                "SELECT r.manifest_digest, s.state, r.scope_id FROM ukb_recognition_requests r "
                "JOIN ukb_recognition_scopes s ON s.scope_id = r.scope_id WHERE r.request_id = ?",
                (request_id,),
            ).fetchone()
            if row is None or row[0] is None:
                raise KeyError(request_id)
            from .claims import require_visible

            require_visible(db.connection, self.identity, request_id, owner)
            frozen = FrozenRecognition.model_validate_json(read_bytes(db, row[0]))
            if frozen.request_id != request_id:
                raise ValueError("Recognition manifest is bound to another request")
            return frozen

    def read_asset(self, request_id, asset_digest, *, owner=None):
        frozen = self.read(request_id, owner=owner)
        available = (
            {a.digest for a in frozen.assets}
            | {p.image.digest for p in frozen.pages}
            | {figure.image.digest for figure in frozen.figures}
        )
        if asset_digest not in available:
            raise KeyError(asset_digest)
        with storage_stage(self.root, self.identity, read_only=True) as db:
            return read_bytes(db, asset_digest)

    def outcome(self, operation_id, intent_digest):
        import json

        with storage_stage(self.root, self.identity, read_only=True) as db:
            row = db.connection.execute(
                "SELECT r.request_id,r.payload_digest,o.payload_digest,s.state "
                "FROM ukb_recognition_requests r "
                "LEFT JOIN ukb_recognition_outcomes o ON o.request_id=r.request_id "
                "JOIN ukb_recognition_scopes s ON s.scope_id=r.scope_id WHERE r.operation_id=?",
                (operation_id,),
            ).fetchone()
            if row is None:
                return None
            if json.loads(read_bytes(db, row[1])).get("intent_digest") != intent_digest:
                raise CatalogConflict("The operation already accepted another fixed user intent")
            claimed = db.connection.execute(
                "SELECT 1 FROM ukb_recognition_request_claims c JOIN ukb_recognition_scopes s "
                "ON s.scope_id=c.scope_id WHERE c.request_id=? AND s.state='active'",
                (row[0],),
            ).fetchone()
            if row[3] == "active" or claimed:
                raise RecognitionBusy("This recognition action is still active")
            return read_bytes(db, row[2]) if row[2] is not None else None

    def record_outcome(self, request_id, payload, owner):
        with storage_stage(self.root, self.identity) as db:
            content = put_blob(db, payload)
            with db.transaction() as connection:
                self.require_request(connection, request_id, owner)
                connection.execute(
                    "INSERT INTO ukb_recognition_outcomes VALUES (?, ?) "
                    "ON CONFLICT(request_id) DO NOTHING",
                    (request_id, content.digest),
                )
                retain_blob(connection, "recognition-outcome", request_id, "result", content)


def request_payload(
    revision_id,
    settings,
    action,
    previous_request_id=None,
    intent_digest=None,
    approved_vlm_attempts=(),
):
    import json

    return json.dumps(
        {
            "source_revision_id": revision_id,
            "settings": settings.model_dump(mode="json"),
            "policy": digest(["pdf-recognition-v1", settings.model_dump(mode="json")]),
            "action": action,
            "previous_request_id": previous_request_id,
            "intent_digest": intent_digest,
            "unit_key": "body",
            **({"approved_vlm_attempts": approved_vlm_attempts} if approved_vlm_attempts else {}),
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
