"""Narrow reuse of immutable accepted work in explicit new user rounds."""

import json

from .blobs import Blob, retain_blob
from .coordination import storage_stage


def inherit_accepted(work, key, signature=None):
    with storage_stage(work.root, work.identity, read_only=True) as db:
        schema_row = db.connection.execute(
            "SELECT schema_version FROM ukb_meta WHERE singleton=1"
        ).fetchone()
        if schema_row is None or schema_row[0] < 40:
            return
        if not db.connection.execute(
            "SELECT 1 FROM ukb_executions e JOIN ukb_user_rounds r "
            "ON r.application_task_id=e.application_task_id WHERE e.execution_id=? "
            "AND e.state='started' AND e.generation=?",
            (work.execution_id, work.identity.generation),
        ).fetchone():
            return
        if db.connection.execute(
            "SELECT 1 FROM ukb_compile_steps WHERE work_id=? AND step_key=?",
            (work.work_id, key),
        ).fetchone():
            return
    with storage_stage(work.root, work.identity) as db, db.transaction() as connection:
        work._active(connection)
        row = connection.execute(
            "SELECT s.work_id,s.request_digest,s.result_digest,s.metadata_json "
            "FROM ukb_compile_steps s JOIN ukb_compile_work old ON old.work_id=s.work_id "
            "JOIN ukb_compile_work new ON new.work_id=? "
            "LEFT JOIN ukb_compile_records old_contract ON old_contract.work_id=old.work_id "
            "AND old_contract.step_key='request-contract' "
            "LEFT JOIN ukb_compile_records new_contract ON new_contract.work_id=new.work_id "
            "AND new_contract.step_key='request-contract' "
            "WHERE old.work_id!=new.work_id AND old.object_json=new.object_json "
            "AND old.conditions_json=new.conditions_json AND s.step_key=? "
            "AND old_contract.request_digest IS new_contract.request_digest "
            "AND old_contract.record_json IS new_contract.record_json "
            "AND NOT EXISTS (SELECT 1 FROM ukb_executions e WHERE "
            "e.model_budget_id=old.model_budget_id "
            "AND e.state IN ('started','stopping')) "
            + ("AND s.request_digest=? " if signature else "")
            + "ORDER BY old.rowid DESC LIMIT 1",
            (work.work_id, key, signature) if signature else (work.work_id, key),
        ).fetchone()
        if row is None:
            return
        changed = connection.execute(
            "INSERT INTO ukb_compile_steps VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (work.work_id, key, row[1], row[2], row[3]),
        ).rowcount
        if not changed:
            return
        metadata = json.loads(row[3])
        for slot, digest in ((key, row[2]), ("metadata:" + key, metadata["metadata_digest"])):
            size = connection.execute(
                "SELECT byte_count FROM ukb_blobs WHERE digest=?", (digest,)
            ).fetchone()[0]
            retain_blob(connection, "compile-step", work.work_id, slot, Blob(digest, size))
        connection.execute(
            "INSERT INTO ukb_recognition_inherited_steps VALUES (?, ?, ?, ?, ?)",
            (work.work_id, key, row[0], row[1], row[2]),
        )
        # Preserve original provider receipts independently of retiring the old work.
        for response_id, content, attributes in connection.execute(
            "SELECT response_id,content_digest,metadata_digest FROM ukb_compile_responses "
            "WHERE work_id=? AND step_key=? AND request_digest=?",
            (row[0], key, row[1]),
        ).fetchall():
            for suffix, digest in (("content", content), ("metadata", attributes)):
                size = connection.execute(
                    "SELECT byte_count FROM ukb_blobs WHERE digest=?", (digest,)
                ).fetchone()[0]
                retain_blob(
                    connection,
                    "compile-inheritance",
                    work.work_id,
                    f"{key}:{response_id}:{suffix}",
                    Blob(digest, size),
                )
