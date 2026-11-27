"""Local recognition status and evidence; inspection never installs or dispatches."""

import json

from ultrakb.knowledge_scope import resolve_scope
from ultrakb.recognition.claims import require_visible
from ultrakb.recognition.models import FrozenRecognition
from ultrakb.recognition.recovery import reconcile
from ultrakb.recognition.store import RecognitionStore
from ultrakb.storage.blobs import read_bytes
from ultrakb.storage.coordination import storage_stage


def processing_gate(catalog, processing_id):
    """Read the gate bound to this exact visible processing, without dispatching."""
    from ultrakb.storage.recognition_binding import require_binding, require_processing_visible

    with storage_stage(catalog.root, catalog.identity, read_only=True) as db:
        require_processing_visible(db, processing_id)
        return require_binding(db, processing_id)


def processing_summary(catalog, processing):
    """Project recognition metadata from this processing's retained manifest."""
    from ultrakb.recognition.models import FrozenRecognition
    from ultrakb.storage.recognition_binding import MANIFEST_PATH

    gate = processing_gate(catalog, processing.processing_id)
    if gate is None:
        return None
    manifest = next(file for file in processing.files if file.path == MANIFEST_PATH)
    frozen = FrozenRecognition.model_validate_json(
        catalog.read_processed(processing.processing_id, MANIFEST_PATH)
    )
    if frozen.source_revision_id != processing.source_revision_id or frozen.gate != gate:
        raise ValueError("Recognition metadata differs from the selected processing")
    return {
        "request_id": frozen.request_id,
        "manifest_digest": manifest.digest,
        "classification": frozen.classification,
        "gate": frozen.gate,
        "gaps": [gap.model_dump(mode="json") for gap in frozen.gaps],
    }


def recognition_status(kb_dir, request_id, *, scope=None):
    """Preserve the legacy explicit read's abandoned-round reconciliation."""
    scope = resolve_scope(kb_dir, scope)
    store = RecognitionStore(kb_dir, scope.knowledge.identity)
    reconcile(store)
    return recognition_snapshot(kb_dir, request_id, scope=scope)


def recognition_snapshot(kb_dir, request_id, *, scope=None):
    """Read saved evidence without reconciling this or any other user round."""
    scope = resolve_scope(kb_dir, scope)
    identity = scope.knowledge.identity
    with storage_stage(kb_dir, identity, read_only=True) as db:
        db.connection.execute("BEGIN")
        row = db.connection.execute(
            "SELECT r.source_revision_id,r.manifest_digest,r.unit_revision_id,s.state "
            "FROM ukb_recognition_requests r JOIN ukb_recognition_scopes s ON "
            "s.scope_id=r.scope_id "
            "WHERE r.request_id=?",
            (request_id,),
        ).fetchone()
        if row is None:
            raise KeyError(request_id)
        require_visible(db.connection, identity, request_id)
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
        candidates = []
        for page, result in db.connection.execute(
            "SELECT page,result_digest FROM ukb_recognition_attempts "
            "WHERE request_id=? AND state='candidate' AND result_digest IS NOT NULL "
            "ORDER BY rowid DESC LIMIT 20",
            (request_id,),
        ):
            value = json.loads(read_bytes(db, result))
            candidates.append(
                {
                    "page": page,
                    "result_digest": result,
                    "text_preview": value["text"][:16000],
                    "reason": value.get("candidate_reason"),
                    "raw": value["raw"],
                }
            )
        frozen = FrozenRecognition.model_validate_json(read_bytes(db, row[1])) if row[1] else None
        if frozen and (frozen.request_id != request_id or frozen.source_revision_id != row[0]):
            raise ValueError("Recognition manifest does not match the selected request")
    return {
        "request_id": request_id,
        "source_revision_id": row[0],
        "manifest_digest": row[1],
        "unit_revision_id": row[2],
        "state": row[3],
        "frozen": frozen.model_dump(mode="json") if frozen else None,
        "checkpoints": checkpoints,
        "candidates": candidates,
        "automatic_work": False,
    }
