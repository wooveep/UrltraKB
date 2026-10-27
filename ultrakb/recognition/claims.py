"""Recover an exact request without changing its historical content or visibility."""

from ultrakb.storage.coordination import storage_stage


def require_scope_available(connection, scope_id):
    from .store import RecognitionBusy

    conflict = connection.execute(
        "WITH owned AS (SELECT request_id FROM ukb_recognition_requests WHERE scope_id=? "
        "UNION SELECT request_id FROM ukb_recognition_request_claims WHERE scope_id=?) "
        "SELECT 1 FROM owned o JOIN ukb_recognition_requests q ON q.request_id=o.request_id "
        "JOIN ukb_recognition_scopes s ON s.scope_id=q.scope_id "
        "WHERE s.state='active' AND s.scope_id!=? UNION "
        "SELECT 1 FROM owned o JOIN ukb_recognition_request_claims c "
        "ON c.request_id=o.request_id JOIN ukb_recognition_scopes s ON s.scope_id=c.scope_id "
        "WHERE s.state='active' AND s.scope_id!=? LIMIT 1",
        (scope_id, scope_id, scope_id, scope_id),
    ).fetchone()
    if conflict is not None:
        raise RecognitionBusy("Another active round owns a request recovered by this scope")


def claim_existing(store, request_id, owner):
    from .store import RecognitionBusy, require_owner

    with storage_stage(store.root, store.identity) as db, db.transaction() as connection:
        require_owner(connection, store.identity, owner)
        row = connection.execute(
            "SELECT q.scope_id,q.manifest_digest,q.unit_revision_id,s.state,s.generation "
            "FROM ukb_recognition_requests q JOIN ukb_recognition_scopes s "
            "ON s.scope_id=q.scope_id "
            "WHERE q.request_id=?",
            (request_id,),
        ).fetchone()
        if row is None:
            raise KeyError(request_id)
        if row[0] == owner.scope_id:
            return
        if row[3] == "active" or row[4] != store.identity.generation:
            raise RecognitionBusy("The original request cannot be recovered by this scope")
        if connection.execute(
            "SELECT 1 FROM ukb_recognition_request_claims c JOIN ukb_recognition_scopes s "
            "ON s.scope_id=c.scope_id WHERE c.request_id=? AND s.state='active' "
            "AND c.scope_id!=?",
            (request_id, owner.scope_id),
        ).fetchone():
            raise RecognitionBusy("Another active scope already recovered this request")
        connection.execute(
            "INSERT INTO ukb_recognition_request_claims VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (request_id, owner.scope_id, row[1], row[2]),
        )


def require_visible(connection, identity, request_id, owner=None, *, include_recovery=False):
    """Historical content may be public while a recovery round's new facts are private."""
    from .store import RecognitionBusy, require_owner
    from .visibility import public_manifest

    if not include_recovery and public_manifest(connection, request_id):
        return

    scopes = connection.execute(
        "SELECT s.scope_id FROM ukb_recognition_requests q JOIN ukb_recognition_scopes s "
        "ON s.scope_id=q.scope_id WHERE q.request_id=? AND s.state='active' UNION "
        "SELECT s.scope_id FROM ukb_recognition_request_claims c JOIN ukb_recognition_scopes s "
        "ON s.scope_id=c.scope_id WHERE c.request_id=? AND s.state='active' "
        "AND (c.baseline_manifest_digest IS NULL OR ?)",
        (request_id, request_id, include_recovery),
    ).fetchall()
    for (scope_id,) in scopes:
        if owner is None or owner.scope_id != scope_id:
            raise RecognitionBusy("The outer recognition round is still active")
        require_owner(connection, identity, owner)
