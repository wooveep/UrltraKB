"""Durable public receipts survive later recovery of the same outer scope."""

from ultrakb.storage.blobs import Blob, retain_blob


def expose_scope(connection, scope_id):
    """Commit visibility with legal scope termination, without copying CAS bytes."""
    eligible = (
        "WITH eligible AS (SELECT q.request_id,q.manifest_digest "
        "FROM ukb_recognition_requests q WHERE (q.scope_id=? OR EXISTS "
        "(SELECT 1 FROM ukb_recognition_request_claims a "
        "WHERE a.request_id=q.request_id AND a.scope_id=?)) "
        "AND NOT EXISTS (SELECT 1 FROM ukb_recognition_request_claims a "
        "JOIN ukb_recognition_scopes s ON s.scope_id=a.scope_id "
        "WHERE a.request_id=q.request_id AND s.state='active' AND s.scope_id!=?) "
        "AND NOT EXISTS (SELECT 1 FROM ukb_recognition_scopes s "
        "WHERE s.scope_id=q.scope_id AND s.state='active' AND s.scope_id!=?)) "
    )
    parameters = (scope_id, scope_id, scope_id, scope_id)
    results = connection.execute(
        eligible
        + "SELECT DISTINCT c.result_digest,b.byte_count FROM ukb_recognition_checkpoints c "
        "JOIN eligible q ON q.request_id=c.request_id "
        "JOIN ukb_blobs b ON b.digest=c.result_digest UNION "
        "SELECT r.digest,b.byte_count FROM ukb_blob_refs r "
        "JOIN ukb_blobs b ON b.digest=r.digest "
        "WHERE r.owner_kind='recognition-visual-scope' AND r.owner_id=?",
        (*parameters, scope_id),
    ).fetchall()
    for key, size in results:
        retain_blob(connection, "recognition-public-result", key, "content", Blob(key, size))
    manifests = connection.execute(
        eligible + "SELECT q.request_id,q.manifest_digest,b.byte_count FROM eligible q "
        "JOIN ukb_blobs b ON b.digest=q.manifest_digest",
        parameters,
    ).fetchall()
    for request_id, key, size in manifests:
        retain_blob(
            connection, "recognition-public-manifest", request_id, "manifest", Blob(key, size)
        )
    processing = connection.execute(
        eligible + "SELECT p.processing_id,p.manifest_digest,b.byte_count "
        "FROM ukb_processing_recognition p JOIN eligible q ON q.request_id=p.request_id "
        "JOIN ukb_blobs b ON b.digest=p.manifest_digest",
        parameters,
    ).fetchall()
    for processing_id, key, size in processing:
        retain_blob(
            connection, "recognition-public-processing", processing_id, "manifest", Blob(key, size)
        )


def public_manifest(connection, request_id):
    return (
        connection.execute(
            "SELECT 1 FROM ukb_blob_refs b JOIN ukb_recognition_requests q "
            "ON q.request_id=b.owner_id AND q.manifest_digest=b.digest "
            "WHERE b.owner_kind='recognition-public-manifest' AND b.owner_id=? "
            "AND b.slot='manifest'",
            (request_id,),
        ).fetchone()
        is not None
    )


def public_processing(connection, processing_id):
    return (
        connection.execute(
            "SELECT 1 FROM ukb_blob_refs r JOIN ukb_processing_recognition p "
            "ON p.processing_id=r.owner_id AND p.manifest_digest=r.digest "
            "WHERE r.owner_kind='recognition-public-processing' AND r.owner_id=? "
            "AND r.slot='manifest'",
            (processing_id,),
        ).fetchone()
        is not None
    )
