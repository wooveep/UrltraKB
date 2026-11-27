"""Bounded persisted recognition facts; inspecting them never repairs or dispatches."""

import json
from collections import Counter

from ultrakb.knowledge_scope import resolve_scope
from ultrakb.recognition.claims import require_visible
from ultrakb.recognition.cloud_state import read_previous_submission, unresolved_page_attempts
from ultrakb.recognition.models import FrozenRecognition, RecognitionSettings
from ultrakb.storage.blobs import read_bytes
from ultrakb.storage.coordination import storage_stage
from ultrakb.storage.recognition_binding import require_processing_visible
from ultrakb.task_records import TaskBudget

RECORD_LIMIT = 20


def current_vlm_recovery(root, identity, source_id):
    from ultrakb.config import resolve_effective_config
    from ultrakb.storage.catalog_store import CatalogStore
    from ultrakb.storage.recognition_binding import pending_vlm_revalidation

    catalog = CatalogStore(root, identity)
    unit = catalog.unit_for_source(source_id, key="body")
    if unit is None:
        return {}
    with storage_stage(root, identity, read_only=True) as db:
        row = db.connection.execute(
            "SELECT request_id FROM ukb_processing_recognition WHERE processing_id=?",
            (unit.processing_id,),
        ).fetchone()
        if row is None:
            return {}
        require_processing_visible(db, unit.processing_id)
        unresolved = unresolved_page_attempts(db, row[0])
        revalidation = pending_vlm_revalidation(db, unit.processing_id)
    result = {}
    if unresolved and resolve_effective_config(root)[0].get("parser_provider") == "vlm_ocr":
        result["vlm_unknown_pages"] = sorted({page for _, page in unresolved})
    if revalidation:
        result["vlm_revalidation_pages"] = sorted({page for page, _ in revalidation})
    return result


def _budget(identity, maximum, used, deadline):
    return TaskBudget(
        model_budget_id=identity,
        max_calls=maximum,
        used=used,
        remaining=None if maximum is None else max(0, maximum - used),
        deadline_at=deadline,
    ).model_dump(mode="json")


def recognition_diagnostics(kb_dir, request_id, *, scope=None):
    """Inspect one visible request; hints require a fresh preview before any action."""
    scope = resolve_scope(kb_dir, scope)
    identity = scope.knowledge.identity
    with storage_stage(kb_dir, identity, read_only=True) as db:
        # Authorization and facts must share one WAL snapshot while other controllers write.
        db.connection.execute("BEGIN")
        request = db.connection.execute(
            "SELECT q.operation_id,q.source_revision_id,q.manifest_digest,"
            "q.unit_revision_id,s.state,q.payload_digest FROM ukb_recognition_requests q "
            "JOIN ukb_recognition_scopes s ON s.scope_id=q.scope_id WHERE q.request_id=?",
            (request_id,),
        ).fetchone()
        if request is None:
            raise KeyError(request_id)
        require_visible(db.connection, identity, request_id, include_recovery=True)
        processing = (
            db.connection.execute(
                "SELECT p.processing_id FROM ukb_unit_revisions u "
                "JOIN ukb_processing_recognition p ON p.processing_id=u.processing_id "
                "WHERE u.unit_revision_id=? AND p.request_id=? AND p.manifest_digest=?",
                (request[3], request_id, request[2]),
            ).fetchone()
            if request[3]
            else None
        )
        if request[3] and processing is None:
            raise ValueError("Recognition target does not match its retained binding")
        if processing:
            require_processing_visible(db, processing[0])
        runs = []
        for row in db.connection.execute(
            "SELECT r.run_id,r.execution_id,r.model_budget_id,e.state,b.max_calls,b.used,"
            "b.deadline_at,q.max_calls,q.used,q.deadline_at FROM ukb_recognition_runs r "
            "JOIN ukb_executions e ON e.execution_id=r.execution_id "
            "JOIN ukb_model_budgets b ON b.model_budget_id=r.model_budget_id "
            "LEFT JOIN ukb_recognition_quotas q ON q.model_budget_id=r.model_budget_id "
            "WHERE r.request_id=? ORDER BY r.rowid DESC LIMIT ?",
            (request_id, RECORD_LIMIT),
        ):
            runs.append(
                {
                    "run_id": row[0],
                    "execution_id": row[1],
                    "state": row[3],
                    "model_budget": _budget(row[2], row[4], row[5], row[6]),
                    "ocr_budget": None
                    if row[7] is None
                    else _budget(row[2], row[7], row[8], row[9]),
                }
            )
        attempts = [
            {
                "attempt_id": row[0],
                "run_id": row[1],
                "page": row[2],
                "backend": row[3],
                "state": row[4],
                "result_digest": row[5],
                "cloud_state": row[6],
                "job_known": row[7] is not None,
            }
            for row in db.connection.execute(
                "SELECT a.attempt_id,a.run_id,a.page,a.backend,a.state,a.result_digest,"
                "c.state,c.job_id FROM ukb_recognition_attempts a "
                "LEFT JOIN ukb_recognition_cloud_continuations x ON x.attempt_id=a.attempt_id "
                "LEFT JOIN ukb_recognition_cloud_submissions c "
                "ON c.submission_id=coalesce(x.submission_id,a.attempt_id) "
                "WHERE a.request_id=? ORDER BY a.rowid DESC LIMIT ?",
                (request_id, RECORD_LIMIT),
            )
        ]
        counts = {
            name: db.connection.execute(
                f"SELECT count(*) FROM ukb_recognition_{name} WHERE request_id=?", (request_id,)
            ).fetchone()[0]
            for name in ("runs", "attempts", "checkpoints")
        }
        submissions = {
            row[0]: (row[1], row[2] is not None, row[3] != "verified")
            for row in db.connection.execute(
                "SELECT c.submission_id,c.state,c.job_id,a.state "
                "FROM ukb_recognition_attempts a "
                "LEFT JOIN ukb_recognition_cloud_continuations x ON x.attempt_id=a.attempt_id "
                "JOIN ukb_recognition_cloud_submissions c "
                "ON c.submission_id=coalesce(x.submission_id,a.attempt_id) "
                "WHERE a.request_id=? ORDER BY a.rowid",
                (request_id,),
            )
        }
        frozen = (
            FrozenRecognition.model_validate_json(read_bytes(db, request[2]))
            if request[2]
            else None
        )
        if frozen and (frozen.request_id != request_id or frozen.source_revision_id != request[1]):
            raise ValueError("Recognition manifest does not match the selected request")
        settings = RecognitionSettings.model_validate(
            json.loads(read_bytes(db, request[5]))["settings"]
        )
        if frozen and settings.route == "cloud_full":
            pending = {(g.page, g.region) for g in frozen.gaps if g.kind == "body" and g.required}
            inputs = {p.image.digest for p in frozen.pages if (p.page, "page") in pending}
            inputs.update(
                f.image.digest for f in frozen.figures if (f.page, f"figure:{f.ordinal}") in pending
            )
            for input_digest in sorted(inputs):
                prior = read_previous_submission(db, request_id, input_digest, public_only=True)
                if prior:
                    submissions[prior[0]] = (prior[3], prior[4] is not None, True)
            for attempt_id, _ in unresolved_page_attempts(db, request_id):
                submissions.setdefault(attempt_id, ("unknown", False, True))
        cloud_states = dict(sorted(Counter(row[0] for row in submissions.values()).items()))
        unfinished_known_jobs = sum(
            state in {"job_known", "done"} and job_known and unfinished
            for state, job_known, unfinished in submissions.values()
        )
    point = "request_retained"
    if counts["attempts"]:
        point = "dispatch_intent"
    if counts["checkpoints"]:
        point = "verified_checkpoint"
    if frozen:
        point = "frozen"
    if processing:
        point = "target_bound"
    suggestions = (
        ["resubmit_unknown", "switch_route"] if cloud_states.get("unknown") else ["continue_gaps"]
    )
    if processing and frozen and frozen.gate == "ready" and not cloud_states.get("unknown"):
        suggestions = ["downstream_only"]
    if unfinished_known_jobs:
        suggestions.insert(0, "collect_assets")
    return {
        "schema_version": 1,
        "request_id": request_id,
        "operation_id": request[0],
        "source_revision_id": request[1],
        "manifest_digest": request[2],
        "unit_revision_id": request[3],
        "processing_id": processing[0] if processing else None,
        "state": request[4],
        "gate": frozen.gate if frozen else None,
        "last_persisted_point": point,
        "runs": runs,
        "attempts": attempts,
        "counts": counts,
        "cloud_state_counts": cloud_states,
        "unfinished_known_jobs": unfinished_known_jobs,
        "record_limit": RECORD_LIMIT,
        "truncated": {
            "runs": counts["runs"] > len(runs),
            "attempts": counts["attempts"] > len(attempts),
        },
        "next_step": {
            "requires_preview": True,
            "suggested_actions": suggestions,
        },
        "automatic_work": False,
    }
