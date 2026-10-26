"""Local recognition status and evidence; inspection never installs or dispatches."""

import json

from ultrakb.knowledge_scope import resolve_scope
from ultrakb.recognition.claims import require_visible
from ultrakb.recognition.recovery import reconcile
from ultrakb.recognition.store import RecognitionStore
from ultrakb.storage.blobs import read_bytes
from ultrakb.storage.coordination import storage_stage


def recognition_status(kb_dir, request_id, *, scope=None):
    scope = resolve_scope(kb_dir, scope)
    store = RecognitionStore(kb_dir, scope.knowledge.identity)
    reconcile(store)
    with storage_stage(kb_dir, store.identity, read_only=True) as db:
        row = db.connection.execute(
            "SELECT r.source_revision_id,r.manifest_digest,r.unit_revision_id,s.state "
            "FROM ukb_recognition_requests r JOIN ukb_recognition_scopes s ON "
            "s.scope_id=r.scope_id "
            "WHERE r.request_id=?",
            (request_id,),
        ).fetchone()
        if row is None:
            raise KeyError(request_id)
        require_visible(db.connection, store.identity, request_id)
        checkpoints = [
            {
                "page": page,
                "region": region,
                "result_digest": result,
                "content": json.loads(read_bytes(db, result)),
            }
            for page, region, result in db.connection.execute(
                "SELECT page,region,result_digest FROM ukb_recognition_checkpoints "
                "WHERE request_id=? ORDER BY page,region",
                (request_id,),
            )
        ]
    frozen = store.read(request_id).model_dump(mode="json") if row[1] else None
    return {
        "request_id": request_id,
        "source_revision_id": row[0],
        "manifest_digest": row[1],
        "unit_revision_id": row[2],
        "state": row[3],
        "frozen": frozen,
        "checkpoints": checkpoints,
        "automatic_work": False,
    }
