"""Durable cloud dispatch and bounded reads; a known job always keeps its endpoint."""

import json
from uuid import uuid4

from ultrakb.storage.blobs import read_bytes
from ultrakb.storage.coordination import storage_stage
from ultrakb.storage.execution_store import require_active_execution

from .runtime import RecognitionLimitReached


def _owned(connection, runtime):
    store = runtime.store
    store.require_request(connection, runtime.request_id, runtime.owner, mutable=True)
    require_active_execution(connection, store.identity, runtime.execution.execution_id)


def begin_submission(attempt, endpoint, model, input_digest):
    runtime, store = attempt.runtime, attempt.runtime.store
    with storage_stage(store.root, store.identity) as db, db.transaction() as connection:
        _owned(connection, runtime)
        insert_submission(connection, attempt.attempt_id, endpoint, model, input_digest)


def insert_submission(connection, attempt_id, endpoint, model, input_digest):
    connection.execute(
        "INSERT INTO ukb_recognition_cloud_submissions "
        "VALUES (?, ?, ?, ?, 'dispatch_started', NULL, NULL)",
        (attempt_id, endpoint, model, input_digest),
    )


def latest_page_submission(db, request_id, page, input_digest):
    """Read attempts for this original, including legacy VLM attempts without a submission row."""
    return db.connection.execute(
        "SELECT a.attempt_id,a.request_id,a.state,s.state,s.job_id,scope.state "
        "FROM ukb_recognition_attempts a "
        "JOIN ukb_recognition_requests req ON req.request_id=a.request_id "
        "JOIN ukb_recognition_runs r ON r.run_id=a.run_id "
        "JOIN ukb_recognition_scopes scope ON scope.scope_id=r.scope_id "
        "LEFT JOIN ukb_recognition_cloud_submissions s ON s.submission_id=a.attempt_id "
        "WHERE req.source_revision_id=(SELECT source_revision_id FROM ukb_recognition_requests "
        "WHERE request_id=?) AND a.page=? AND a.input_digest=? AND a.backend='cloud_full' "
        "AND (a.state NOT IN ('failed','interrupted') "
        "OR s.state IN ('unknown','job_known','done')) "
        "ORDER BY a.rowid DESC LIMIT 1",
        (request_id, page, input_digest),
    ).fetchone()


def unresolved_page_attempts(db, request_id):
    """Return closed, unresolved remote sends for the retained original."""
    candidates = db.connection.execute(
        "SELECT DISTINCT a.page,a.input_digest FROM ukb_recognition_attempts a "
        "JOIN ukb_recognition_requests q ON q.request_id=a.request_id "
        "WHERE q.source_revision_id=(SELECT source_revision_id FROM ukb_recognition_requests "
        "WHERE request_id=?) AND a.backend='cloud_full' "
        "AND a.state IN ('dispatch_started','unknown') ORDER BY a.page,a.input_digest",
        (request_id,),
    ).fetchall()
    if not candidates:
        return []
    from .models import FrozenRecognition

    row = db.connection.execute(
        "SELECT manifest_digest FROM ukb_recognition_requests WHERE request_id=?", (request_id,)
    ).fetchone()
    if row and row[0]:
        frozen = FrozenRecognition.model_validate_json(read_bytes(db, row[0]))
        gaps = {
            (gap.page, gap.region)
            for gap in frozen.gaps
            if gap.kind == "body" and gap.required and gap.status != "not_required"
        }
        pending = {
            (page.page, page.image.digest) for page in frozen.pages if (page.page, "page") in gaps
        } | {
            (figure.page, figure.image.digest)
            for figure in frozen.figures
            if (figure.page, f"figure:{figure.ordinal}") in gaps
        }
        candidates = [pair for pair in candidates if pair in pending]
    unresolved = []
    for page, pixels in candidates:
        prior = latest_page_submission(db, request_id, page, pixels)
        if prior is None:
            continue
        attempt_id, _, state, submission_state, job_id, scope_state = prior
        if (
            not job_id
            and scope_state != "active"
            and (state in {"dispatch_started", "unknown"} or submission_state == "unknown")
        ):
            unresolved.append((attempt_id, page))
    return unresolved


def require_vlm_dispatch(db, request_id, page, input_digest):
    from .runtime import RecognitionRecoveryRequired

    prior = latest_page_submission(db, request_id, page, input_digest)
    if prior is None:
        return
    prior_id, previous, attempt_state, submission_state, job_id, scope_state = prior
    if attempt_state == "candidate" and previous == request_id:
        raise RecognitionRecoveryRequired("This round already retained a candidate for this page")
    if job_id and attempt_state != "verified":
        raise RecognitionRecoveryRequired("Continue the known job at its original OCR endpoint")
    if attempt_state not in {"dispatch_started", "unknown"} and submission_state != "unknown":
        return

    message = "Previous cloud submission is unknown; no new POST was made"
    if previous == request_id or scope_state == "active":
        raise RecognitionRecoveryRequired(message)
    payload = _request_intent(db, request_id)
    if payload.get("action") != "resubmit_unknown" or prior_id not in payload.get(
        "approved_vlm_attempts", ()
    ):
        raise RecognitionRecoveryRequired(message)


def _request_intent(db, request_id):
    row = db.connection.execute(
        "SELECT payload_digest FROM ukb_recognition_requests WHERE request_id=?", (request_id,)
    ).fetchone()
    return json.loads(read_bytes(db, row[0])) if row else {}


def update_submission(attempt, submission_id, *, state, job_id=None, capture=None):
    runtime, store = attempt.runtime, attempt.runtime.store
    with storage_stage(store.root, store.identity) as db, db.transaction() as connection:
        _owned(connection, runtime)
        row = connection.execute(
            "SELECT job_id FROM ukb_recognition_cloud_submissions WHERE submission_id=?",
            (submission_id,),
        ).fetchone()
        if row is None or row[0] is not None and job_id is not None and row[0] != job_id:
            raise ValueError("A cloud submission cannot change its known job identity")
        connection.execute(
            "UPDATE ukb_recognition_cloud_submissions SET state=?, job_id=coalesce(job_id,?), "
            "last_capture=coalesce(?,last_capture) WHERE submission_id=?",
            (state, job_id, capture, submission_id),
        )


def previous_submission(store, request_id, input_digest):
    with storage_stage(store.root, store.identity, read_only=True) as db:
        return read_previous_submission(db, request_id, input_digest)


def read_previous_submission(db, request_id, input_digest, *, public_only=False):
    """Resolve the exact original/pixels using an existing read-only storage stage."""
    from .claims import require_visible

    seen, original = set(), None
    while request_id is not None:
        if request_id in seen or len(seen) >= 1024:
            raise ValueError("Cannot safely resolve the previous cloud submission chain")
        seen.add(request_id)
        request = db.connection.execute(
            "SELECT source_revision_id,payload_digest FROM ukb_recognition_requests "
            "WHERE request_id=?",
            (request_id,),
        ).fetchone()
        if request is None or original is not None and request[0] != original:
            raise ValueError("Cloud recovery requires the same fixed original revision")
        if public_only:
            require_visible(db.connection, db.identity, request_id, include_recovery=True)
        original = request[0]
        row = db.connection.execute(
            "SELECT s.submission_id,s.endpoint,s.model,s.state,s.job_id "
            "FROM ukb_recognition_attempts a "
            "LEFT JOIN ukb_recognition_cloud_continuations c ON c.attempt_id=a.attempt_id "
            "JOIN ukb_recognition_cloud_submissions s "
            "ON s.submission_id=coalesce(c.submission_id,a.attempt_id) "
            "WHERE a.request_id=? AND s.input_digest=? ORDER BY a.rowid DESC LIMIT 1",
            (request_id, input_digest),
        ).fetchone()
        if row is not None:
            return row
        request_id = json.loads(read_bytes(db, request[1])).get("previous_request_id")
    return None


def admit_read(attempt, kind):
    runtime, store = attempt.runtime, attempt.runtime.store
    runtime.check()
    with storage_stage(store.root, store.identity) as db, db.transaction() as connection:
        _owned(connection, runtime)
        count, spent = connection.execute(
            "SELECT count(*),coalesce(sum(coalesce(actual_bytes,reserved_bytes)),0) "
            "FROM ukb_recognition_cloud_events WHERE model_budget_id=?",
            (runtime.execution.model_budget_id,),
        ).fetchone()
        limit = min(runtime.settings.max_output_bytes, runtime.settings.max_download_bytes - spent)
        if count >= runtime.settings.max_cloud_requests or limit <= 0:
            raise RecognitionLimitReached("The captured OCR read/byte allowance is exhausted")
        event = uuid4().hex
        connection.execute(
            "INSERT INTO ukb_recognition_cloud_events VALUES (?, ?, ?, ?, ?, NULL)",
            (event, runtime.execution.model_budget_id, runtime.execution.execution_id, kind, limit),
        )
    return event, limit


def finish_read(attempt, event, size):
    runtime, store = attempt.runtime, attempt.runtime.store
    with storage_stage(store.root, store.identity) as db, db.transaction() as connection:
        _owned(connection, runtime)
        connection.execute(
            "UPDATE ukb_recognition_cloud_events SET actual_bytes=? WHERE event_id=? "
            "AND actual_bytes IS NULL",
            (size, event),
        )


def retain_continuation(attempt, submission_id):
    runtime, store = attempt.runtime, attempt.runtime.store
    with storage_stage(store.root, store.identity) as db, db.transaction() as connection:
        _owned(connection, runtime)
        connection.execute(
            "INSERT INTO ukb_recognition_cloud_continuations VALUES (?, ?)",
            (attempt.attempt_id, submission_id),
        )
