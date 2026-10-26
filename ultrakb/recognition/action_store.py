"""Fixed downstream intent and visibility while reusing an existing processing target."""

from ultrakb.storage.blobs import put_blob, read_bytes, retain_blob
from ultrakb.storage.coordination import storage_stage

from .store import RecognitionBusy, require_owner


def outcome(store, operation, intent):
    with storage_stage(store.root, store.identity, read_only=True) as db:
        row = db.connection.execute(
            "SELECT a.intent_digest,a.payload_digest,s.state FROM "
            "ukb_recognition_action_outcomes a "
            "JOIN ukb_recognition_scopes s ON s.scope_id=a.scope_id WHERE a.operation_id=?",
            (operation,),
        ).fetchone()
        if row is None:
            return None
        if row[0] != intent:
            raise ValueError("The action already accepted a different fixed intent")
        if row[2] == "active":
            raise RecognitionBusy("The downstream action is still active")
        return read_bytes(db, row[1])


def bind_input(store, owner, unit_revision, execution_id, *, operation_id):
    with storage_stage(store.root, store.identity) as db, db.transaction() as connection:
        from ultrakb.storage.execution_store import require_active_execution

        require_owner(connection, store.identity, owner)
        require_active_execution(connection, store.identity, execution_id)
        connection.execute(
            "INSERT INTO ukb_recognition_action_executions VALUES (?, ?, ?, ?) "
            "ON CONFLICT DO NOTHING",
            (operation_id, execution_id, owner.scope_id, unit_revision),
        )
        baseline = connection.execute(
            "SELECT coalesce(max(rowid),0) FROM ukb_knowledge_revisions"
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO ukb_recognition_scope_inputs VALUES (?, ?, ?, ?) "
            "ON CONFLICT(scope_id,unit_revision_id) DO NOTHING",
            (owner.scope_id, unit_revision, baseline, execution_id),
        )


def record(store, owner, operation_id, intent, result):
    import json
    from dataclasses import asdict

    with storage_stage(store.root, store.identity) as db:
        content = put_blob(
            db, json.dumps(asdict(result), ensure_ascii=False, sort_keys=True).encode()
        )
        with db.transaction() as connection:
            require_owner(connection, store.identity, owner)
            connection.execute(
                "INSERT INTO ukb_recognition_action_outcomes VALUES (?, ?, ?, ?)",
                (operation_id, owner.scope_id, intent, content.digest),
            )
            retain_blob(connection, "recognition-action", operation_id, "outcome", content)
    return result


def publication_matches(store, operation_id, expected, current, view_id):
    """Accept only this operation's native receipts or its active batch's receipts."""
    from .store import active_owner

    with storage_stage(store.root, store.identity, read_only=True) as db:
        owner = active_owner()
        if owner is not None:
            require_owner(db.connection, store.identity, owner)
        visited = set()
        while current != expected:
            if current is None or current in visited or len(visited) >= 1024:
                return False
            visited.add(current)
            receipt = db.connection.execute(
                "SELECT r.expected_publication FROM ukb_publication_receipts p "
                "JOIN ukb_knowledge_revisions r ON r.revision_id=p.revision_id "
                "AND r.publication_id=p.publication_id "
                "WHERE p.publication_id=? AND p.generation=? AND r.view_id=? "
                "AND r.state='published' AND EXISTS "
                "(SELECT 1 FROM ukb_recognition_action_executions a "
                "WHERE a.execution_id=p.execution_id "
                "AND (a.operation_id=? OR a.scope_id=?) AND a.unit_revision_id IN "
                "(SELECT unit_revision_id FROM ukb_revision_inputs "
                "WHERE revision_id=r.revision_id))",
                (
                    current,
                    store.identity.generation,
                    view_id,
                    operation_id,
                    owner.scope_id if owner else None,
                ),
            ).fetchone()
            if receipt is None:
                return False
            current = receipt[0]
    return True
