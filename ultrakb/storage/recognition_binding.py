"""Recognition bindings commit with processing ready and unit target transitions."""

from ultrakb.recognition.models import FrozenRecognition
from ultrakb.recognition.store import RecognitionBusy, RecognitionStore, active_owner, require_owner

from .catalog_store import CatalogConflict

MANIFEST_PATH = "recognition.manifest.json"


def bind_processing(db, connection, processing_id, request_id, captured, owner, frozen):
    if request_id is None:
        if any(f.path == MANIFEST_PATH for f in captured):
            raise ValueError("Recognition marker requires its exact request binding")
        return
    store = RecognitionStore(db.root, db.identity)
    store.require_request(connection, request_id, owner)
    row = connection.execute(
        "SELECT source_revision_id, manifest_digest FROM ukb_recognition_requests "
        "WHERE request_id=?",
        (request_id,),
    ).fetchone()
    marker = next((f for f in captured if f.path == MANIFEST_PATH), None)
    if marker is None or marker.digest != row[1]:
        raise CatalogConflict("Processing must retain the exact frozen recognition manifest")
    processing = connection.execute(
        "SELECT source_revision_id FROM ukb_processing_versions WHERE processing_id=?",
        (processing_id,),
    ).fetchone()
    if processing != (row[0],):
        raise CatalogConflict("Recognition belongs to a different source revision")
    if not isinstance(frozen, FrozenRecognition) or frozen.request_id != request_id:
        raise CatalogConflict("Processing requires its validated request manifest")
    connection.execute(
        "INSERT INTO ukb_processing_recognition VALUES (?, ?, ?, ?) "
        "ON CONFLICT(processing_id) DO NOTHING",
        (processing_id, request_id, row[1], frozen.gate),
    )


def recognition_target(db, connection, processing_id, owner):
    row = connection.execute(
        "SELECT r.request_id, r.unit_revision_id, r.source_generation, r.unit_generation "
        "FROM ukb_processing_recognition b JOIN ukb_recognition_requests r "
        "ON r.request_id=b.request_id WHERE b.processing_id=?",
        (processing_id,),
    ).fetchone()
    if row is None:
        return None
    if row[1] is None:
        if owner is None:
            raise CatalogConflict("Recognition target requires the active round owner")
        RecognitionStore(db.root, db.identity).require_request(connection, row[0], owner)
    return row


def require_binding(db, processing_id):
    if _predecessor(db):
        return
    row = db.connection.execute(
        "SELECT b.gate, b.manifest_digest, r.manifest_digest "
        "FROM ukb_processing_recognition b JOIN ukb_recognition_requests r "
        "ON r.request_id=b.request_id WHERE b.processing_id=?",
        (processing_id,),
    ).fetchone()
    marker = db.connection.execute(
        "SELECT digest FROM ukb_blob_refs WHERE owner_kind='processing-version' "
        "AND owner_id=? AND slot=?",
        (processing_id, "file:" + MANIFEST_PATH),
    ).fetchone()
    if marker is None and row is None:
        return
    if row is None or marker != (row[1],) or row[1] != row[2]:
        raise CatalogConflict("Recognition result has an incomplete fixed binding")
    return row[0]


def require_gate(db, processing_id):
    gate = require_binding(db, processing_id)
    if gate is None:
        return
    if gate not in {"ready", "ready_with_gaps"}:
        raise CatalogConflict("Necessary PDF body is incomplete; recognition must continue first")
    if pending_vlm_revalidation(db, processing_id):
        raise CatalogConflict(
            "Retained VLM OCR has unverified coverage; continue recognition before compiling"
        )


def pending_vlm_revalidation(db, processing_id):
    from ultrakb.recognition.reuse import unverified_vlm_locations

    from .blobs import read_bytes

    row = db.connection.execute(
        "SELECT manifest_digest FROM ukb_processing_recognition WHERE processing_id=?",
        (processing_id,),
    ).fetchone()
    if row is None:
        return set()
    frozen = FrozenRecognition.model_validate_json(read_bytes(db, row[0]))
    return unverified_vlm_locations(db, frozen)


def _predecessor(db):
    return db.connection.execute(
        "SELECT schema_version FROM ukb_meta WHERE singleton=1"
    ).fetchone() == (39,)


def require_processing_visible(db, processing_id):
    if _predecessor(db):
        return
    require_binding(db, processing_id)
    from ultrakb.recognition.visibility import public_processing

    if public_processing(db.connection, processing_id):
        return
    rows = db.connection.execute(
        "SELECT s.scope_id FROM ukb_processing_recognition b "
        "JOIN ukb_recognition_requests r ON r.request_id=b.request_id "
        "JOIN ukb_recognition_scopes s ON s.scope_id=r.scope_id "
        "WHERE b.processing_id=? AND s.state='active' UNION "
        "SELECT s.scope_id FROM ukb_processing_recognition b "
        "JOIN ukb_recognition_request_claims c ON c.request_id=b.request_id "
        "JOIN ukb_recognition_scopes s ON s.scope_id=c.scope_id "
        "WHERE b.processing_id=? AND s.state='active' AND c.baseline_unit_revision_id IS NULL",
        (processing_id, processing_id),
    ).fetchall()
    for (scope_id,) in rows:
        owner = active_owner()
        if owner is None or owner.scope_id != scope_id:
            raise RecognitionBusy("The result belongs to an active user round")
        require_owner(db.connection, db.identity, owner)


def require_revision_visible(db, revision_id):
    if _predecessor(db):
        return
    active = db.connection.execute(
        "SELECT DISTINCT s.scope_id FROM ukb_recognition_scope_inputs i "
        "JOIN ukb_recognition_scopes s ON s.scope_id=i.scope_id "
        "JOIN ukb_knowledge_revisions r ON r.revision_id=? AND r.rowid>i.baseline_revision_row "
        "WHERE s.state='active' AND i.unit_revision_id IN "
        "(SELECT unit_revision_id FROM ukb_revision_inputs WHERE revision_id=? "
        "UNION SELECT unit_revision_id FROM ukb_revision_page_inputs WHERE revision_id=?)",
        (revision_id, revision_id, revision_id),
    ).fetchall()
    for (scope_id,) in active:
        owner = active_owner()
        if owner is None or owner.scope_id != scope_id:
            raise RecognitionBusy("The publication belongs to an active downstream round")
        require_owner(db.connection, db.identity, owner)
    rows = db.connection.execute(
        "SELECT DISTINCT v.processing_id FROM ukb_unit_revisions v WHERE v.unit_revision_id IN "
        "(SELECT unit_revision_id FROM ukb_revision_inputs WHERE revision_id=? "
        "UNION SELECT unit_revision_id FROM ukb_revision_page_inputs WHERE revision_id=?)",
        (revision_id, revision_id),
    ).fetchall()
    for (processing_id,) in rows:
        require_processing_visible(db, processing_id)
