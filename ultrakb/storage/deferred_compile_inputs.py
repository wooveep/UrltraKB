"""Read accepted plans from the deployments that actually deferred the requested pages."""

import json

from .blobs import read_bytes
from .coordination import storage_stage


def shared_deferred_pages(base, target, paths) -> set[str]:
    """Find unchanged generated pages backed by a peer in the same workbook revision."""
    with storage_stage(base.root, base.identity, read_only=True) as db:
        base._require_publication(db)
        return {
            path
            for (path,) in db.connection.execute(
                "SELECT f.path FROM json_each(?) requested "
                "JOIN ukb_revision_files f ON f.path = requested.value AND f.revision_id = ? "
                "JOIN ukb_revision_generated g ON g.revision_id = f.revision_id "
                "AND g.path = f.path AND g.digest = f.digest "
                "WHERE EXISTS (SELECT 1 FROM ukb_revision_page_inputs i "
                "JOIN ukb_revision_inputs active USING (revision_id, unit_revision_id) "
                "JOIN ukb_unit_revisions peer USING (unit_revision_id) "
                "JOIN ukb_import_units u USING (unit_id) "
                "JOIN ukb_processing_versions p USING (processing_id) "
                "WHERE i.revision_id = f.revision_id AND i.path = f.path "
                "AND u.source_id = ? AND u.unit_id != ? AND p.source_revision_id = ?)",
                (
                    json.dumps(paths),
                    base.publication.revision_id,
                    target.source_id,
                    target.unit_id,
                    target.source_revision_id,
                ),
            )
        }


def retained_deferred_plans(base, unit_revision_id, paths):
    with storage_stage(base.root, base.identity, read_only=True) as db:
        rows = db.connection.execute(
            "SELECT s.step_key, s.result_digest, "
            "json_extract(w.object_json, '$.publication_id') "
            "FROM ukb_revision_import i "
            "JOIN ukb_publication_receipts r ON r.revision_id = i.revision_id "
            "JOIN ukb_publications p ON p.publication_id = r.publication_id "
            "JOIN ukb_pending_attempts a ON a.attempt_id = i.attempt_id "
            "JOIN ukb_executions e ON e.execution_id = a.execution_id "
            "JOIN ukb_compile_work w ON w.model_budget_id = e.model_budget_id "
            "AND json_extract(w.object_json, '$.unit_revision_id') = i.unit_revision_id "
            "AND json_extract(w.object_json, '$.view_id') = p.view_id "
            "JOIN ukb_compile_steps s ON s.work_id = w.work_id "
            "AND s.step_key IN ('resolved-plan', 'plan') "
            "WHERE i.unit_revision_id = ? AND p.view_id = ? "
            "AND p.rowid <= (SELECT rowid FROM ukb_publications WHERE publication_id = ?) "
            "AND EXISTS (SELECT 1 FROM json_each(i.outcome_json, '$.deferred_pages') d "
            "JOIN json_each(?) selected ON selected.value = d.value) "
            "ORDER BY p.rowid DESC, (s.step_key = 'resolved-plan') DESC",
            (unit_revision_id, base.publication.view_id, base.publication_id, json.dumps(paths)),
        )
        return tuple(
            (kind, json.loads(read_bytes(db, digest)), original_base)
            for kind, digest, original_base in rows
        )
