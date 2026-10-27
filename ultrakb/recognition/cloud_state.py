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
        connection.execute(
            "INSERT INTO ukb_recognition_cloud_submissions "
            "VALUES (?, ?, ?, ?, 'dispatch_started', NULL, NULL)",
            (attempt.attempt_id, endpoint, model, input_digest),
        )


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
