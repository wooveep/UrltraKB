"""Tests for per-attempt checkpoint repair quota and lenient request-changed invalidation."""

from __future__ import annotations

import json

import pytest

from ultrakb.agent.page_response import PageResponseError
from ultrakb.compilation_report import collect_compile_report
from ultrakb.compile_checkpoints import digest
from ultrakb.storage.checkpoint_store import CompileCheckpointStore
from ultrakb.storage.coordination import storage_stage
from ultrakb.storage.database import create_database
from ultrakb.storage.execution_store import ExecutionStore
from ultrakb.validation_policy import ValidationMode


def _open_execution(root, identity, *, task_suffix: str):
    executions = ExecutionStore(root, identity)
    return executions.begin(
        "compile",
        fingerprint="fp-test",
        max_calls=10,
        application_task_id=f"{task_suffix:0>32}",
    )


def test_repair_quota_is_scoped_per_execution_attempt_in_lenient_mode(tmp_path):
    root = tmp_path / "kb"
    identity = create_database(root)
    executions = ExecutionStore(root, identity)
    store = CompileCheckpointStore(root, identity)

    # First execution attempt
    exec1 = _open_execution(root, identity, task_suffix="1")
    work1 = store.for_work(
        exec1.model_budget_id,
        object_id={"document": "manual"},
        conditions={"protocol": "v2"},
        execution_id=exec1.execution_id,
        attempt_id="attempt-1",
        policy=ValidationMode.LENIENT,
    )
    sig = digest("same-request")
    work1.claim_generation("plan", sig, stage="compile.concepts-plan")
    work1.claim_repair("plan", sig)

    # Same attempt cannot claim a second repair or another generation
    with pytest.raises(PageResponseError, match="compile_repair_exhausted"):
        work1.claim_repair("plan", sig)
    with pytest.raises(PageResponseError, match="compile_repair_exhausted"):
        work1.require_generation("plan", sig)

    # Finish first execution and start a second user retry execution sharing the same budget
    executions.finish(exec1.execution_id, state="failed", work_settled=True)
    exec2 = executions.begin(
        "compile",
        fingerprint="fp-test",
        max_calls=10,
        resume=exec1.execution_id,
    )
    work2 = store.for_work(
        exec2.model_budget_id,
        object_id={"document": "manual"},
        conditions={"protocol": "v2"},
        execution_id=exec2.execution_id,
        attempt_id="attempt-2",
        policy=ValidationMode.LENIENT,
    )
    # Fresh attempt gets its own repair quota in lenient mode!
    work2.require_generation("plan", sig)
    inv = work2.claim_generation("plan", sig, stage="compile.concepts-plan")
    assert inv
    work2.claim_repair("plan", sig)
    with pytest.raises(PageResponseError, match="compile_repair_exhausted"):
        work2.claim_repair("plan", sig)

    # Strict mode on a new execution still treats prior repair_used as exhausted
    executions.finish(exec2.execution_id, state="failed", work_settled=True)
    exec3 = executions.begin(
        "compile",
        fingerprint="fp-test",
        max_calls=10,
        resume=exec2.execution_id,
    )
    work3_strict = store.for_work(
        exec3.model_budget_id,
        object_id={"document": "manual"},
        conditions={"protocol": "v2"},
        execution_id=exec3.execution_id,
        attempt_id="attempt-3",
        policy=ValidationMode.STRICT,
    )
    with pytest.raises(PageResponseError, match="compile_repair_exhausted"):
        work3_strict.require_generation("plan", sig)


def test_legacy_repair_used_record_without_attempt_id_is_compatible(tmp_path):
    root = tmp_path / "kb"
    identity = create_database(root)
    executions = ExecutionStore(root, identity)
    store = CompileCheckpointStore(root, identity)

    exec1 = _open_execution(root, identity, task_suffix="a")
    work1 = store.for_work(
        exec1.model_budget_id,
        object_id={"document": "legacy-doc"},
        conditions={"protocol": "v1"},
        execution_id=exec1.execution_id,
        policy=ValidationMode.LENIENT,
    )
    sig = digest("legacy-request")
    # Seed a legacy v1.2 record_json that has repair_used=True without repair_attempts
    with storage_stage(root, identity) as db, db.transaction() as conn:
        conn.execute(
            "INSERT INTO ukb_compile_records VALUES (?, ?, ?, ?)",
            (work1.work_id, "summary:1", sig, json.dumps({"repair_used": True})),
        )
    executions.finish(exec1.execution_id, state="failed", work_settled=True)

    # A new retry execution in lenient mode is NOT deadlocked by the historical record
    exec2 = executions.begin(
        "compile",
        fingerprint="fp-test",
        max_calls=10,
        resume=exec1.execution_id,
    )
    work2 = store.for_work(
        exec2.model_budget_id,
        object_id={"document": "legacy-doc"},
        conditions={"protocol": "v1"},
        execution_id=exec2.execution_id,
        policy=ValidationMode.LENIENT,
    )
    work2.require_generation("summary:1", sig)
    work2.claim_generation("summary:1", sig, stage="compile.summary")
    work2.claim_repair("summary:1", sig)

    # Strict mode still honors legacy repair_used=True as exhausted
    with pytest.raises(PageResponseError, match="compile_repair_exhausted"):
        work2.require_generation("summary:1", sig, policy=ValidationMode.STRICT)


def test_lenient_request_changed_invalidates_stale_step_cache_while_strict_rejects(tmp_path):
    root = tmp_path / "kb"
    identity = create_database(root)
    store = CompileCheckpointStore(root, identity)
    exec1 = _open_execution(root, identity, task_suffix="b")

    work = store.for_work(
        exec1.model_budget_id,
        object_id={"document": "mutable-request"},
        conditions={"protocol": "v2"},
        execution_id=exec1.execution_id,
        policy=ValidationMode.LENIENT,
    )
    sig_old = digest("request-v1")
    sig_new = digest("request-v2")

    work.claim_generation("summary:1", sig_old, stage="compile.summary")
    work.save("summary:1", sig_old, {"content": "Old summary"})
    assert work.load("summary:1", sig_old) == {"content": "Old summary"}

    # Strict mode refuses changed request digest
    with pytest.raises(PageResponseError, match="compile_request_changed"):
        work.require_request("summary:1", sig_new, policy=ValidationMode.STRICT)
    with pytest.raises(PageResponseError, match="compile_request_changed"):
        work.save("summary:1", sig_new, {"content": "New summary"}, policy=ValidationMode.STRICT)

    # Lenient mode invalidates stale cache and recomputes cleanly
    with collect_compile_report(policy=ValidationMode.LENIENT) as report:
        work.require_request("summary:1", sig_new)
        assert work.load("summary:1", sig_new) is None
        work.claim_generation("summary:1", sig_new, stage="compile.summary")
        work.save("summary:1", sig_new, {"content": "New summary"})

    assert work.load("summary:1", sig_new) == {"content": "New summary"}
    assert work.load("summary:1", sig_old) is None
    assert any(d.code == "compile_step_cache_invalidated" for d in report.diagnostics)
