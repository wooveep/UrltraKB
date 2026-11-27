"""Focused regression and seam tests for Release 2.0.0 backend architecture fixes.

Covers:
- Application-layer KB recovery under canonical exclusive leases (no private lock/storage leaks)
- Application-layer diagnostics & deferred page retry planning
- ImportLocalRequest.validation_mode end-to-end propagation into TaskManager & worker.py
- Real-time worker SSE producers (unit.diagnostic, unit.page_completed, unit.heartbeat with usage)
- Elimination of scheduler.py Feature Envy into TaskManager private state
- ChatOutbox busy queueing on /api/v1/chat and recovery via PendingDispatcher
- PendingDispatcher lifecycle in FastAPI lifespan
- Unified NativeWatchRegistry backing /api/v1/watch/*
- Skill eval application use case, query.py terminal renderer decoupling, and shared auth/resolve_kb
"""

from __future__ import annotations

import ast
import asyncio
import json
import multiprocessing as mp
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ultrakb import config
from ultrakb.api import create_app
from ultrakb.api_helpers import validate_bearer_token
from ultrakb.application.diagnostics import (
    list_pending_deferred_pages,
    plan_source_page_retry,
    read_source_diagnostics,
)
from ultrakb.application.kb_recovery import diagnose_kb, recover_kb
from ultrakb.application.knowledge_bases import initialize_kb
from ultrakb.application.pages import read_page
from ultrakb.application.skill_eval import evaluate_skill_sync, format_skill_eval_lines
from ultrakb.config import register_kb_alias
from ultrakb.config_snapshot import read_snapshot
from ultrakb.daemon import build_sidecar_app
from ultrakb.locks import atomic_write_json, file_write_lock_held
from ultrakb.mutation import repair_marker
from ultrakb.runtime.chat_outbox import ChatOutbox
from ultrakb.runtime.event_bus import RuntimeEventBus, WorkerHeartbeatEmitter
from ultrakb.runtime.events import RuntimeEventType
from ultrakb.runtime.pending_control import PendingDispatcher
from ultrakb.runtime.records import TaskView, UnitIdentity
from ultrakb.runtime.requests import ImportFile, SavePage
from ultrakb.runtime.scheduler import _Attempt, _Task, drain_progress
from ultrakb.runtime.tasks import TaskManager
from ultrakb.runtime.watch import NativeWatchRegistry
from ultrakb.runtime.worker import WorkerChannel, _apply_validation_mode_override, run_unit
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.database import open_database
from ultrakb.storage.diagnostics_store import DiagnosticsStore
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationSeverity,
)


def _make_kb(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str = "seams-kb") -> Path:
    global_dir = tmp_path / "global-cfg"
    monkeypatch.setattr(config, "GLOBAL_CONFIG_DIR", global_dir)
    monkeypatch.setattr(config, "GLOBAL_CONFIG_PATH", global_dir / "global.yaml")
    kb_dir = tmp_path / "kbs" / name
    initialize_kb(kb_dir, seed_environment=False)
    register_kb_alias(name, kb_dir)
    return kb_dir


@pytest.mark.unit
def test_architecture_seams_static_boundaries():
    """Verify routers, scheduler, and query agent respect layer boundaries."""
    pkg = Path(__file__).resolve().parent.parent / "ultrakb"

    admin_src = (pkg / "api_admin_router.py").read_text(encoding="utf-8")
    for forbidden in ("_fsync_directory", "_preserve_wal", "_validate"):
        assert forbidden not in admin_src, f"api_admin_router must not use private {forbidden}"

    runtime_router_src = (pkg / "api_runtime_router.py").read_text(encoding="utf-8")
    assert "ultrakb.storage" not in runtime_router_src

    task_status_src = (pkg / "runtime/task_status.py").read_text(encoding="utf-8")
    assert "ultrakb.storage" not in task_status_src
    assert "sqlite3" not in task_status_src

    query_src = (pkg / "agent/query.py").read_text(encoding="utf-8")
    assert "terminal_answers" not in query_src
    assert "AnswerRenderer" not in query_src

    for router_name in ("api_chat_router.py", "api_ingest_router.py", "api_watch_router.py"):
        src = (pkg / router_name).read_text(encoding="utf-8")
        assert "def _resolve_kb(" not in src, f"Duplicate _resolve_kb found in {router_name}"

    scheduler_tree = ast.parse((pkg / "runtime/scheduler.py").read_text(encoding="utf-8"))
    private_manager_attrs: list[str] = []
    for node in ast.walk(scheduler_tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "manager"
            and node.attr.startswith("_")
        ):
            private_manager_attrs.append(f"line {node.lineno}: manager.{node.attr}")
    assert not private_manager_attrs, (
        "scheduler.py must collaborate via public TaskManager methods: "
        + ", ".join(private_manager_attrs)
    )


@pytest.mark.integration
def test_kb_recovery_runs_under_exclusive_write_lease_and_clears_repair_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from ultrakb.storage.knowledge_store import KnowledgeStore

    kb_dir = _make_kb(tmp_path, monkeypatch, "recovery-kb")
    with open_database(kb_dir) as db:
        identity = db.identity
        db.connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    store = KnowledgeStore(kb_dir, identity)
    published = store.publish(
        store.prepare_revision(
            {"concepts/from-wal.md": b"# From WAL\n"}, expected=store.bind().publication_id
        )
    )
    db_file = kb_dir / ".ultrakb" / "kb.sqlite"
    wal_file = Path(str(db_file) + "-wal")
    original_wal = wal_file.read_bytes()
    Path(str(db_file) + "-shm").unlink(missing_ok=True)
    atomic_write_json(repair_marker(kb_dir), {"error_type": "SimulatedCrash"})

    diag = diagnose_kb(kb_dir)
    assert diag["missing_wal_shm"] is True
    assert diag["recoverable_wal_shm"] is True
    assert diag["repair_marker_present"] is True

    observed_lock_held: list[bool] = []
    import ultrakb.application.kb_recovery as kb_recovery_mod

    original_repair = kb_recovery_mod.repair_knowledge_base

    def _spy_repair(root: Path):
        observed_lock_held.append(file_write_lock_held(root / ".ultrakb" / "ingest.lock"))
        assert wal_file.read_bytes() == original_wal
        return original_repair(root)

    monkeypatch.setattr(kb_recovery_mod, "repair_knowledge_base", _spy_repair)
    result = recover_kb(kb_dir, rebuild_wal_shm=True, run_repair=True)
    assert result["wal_shm_rebuilt"] is True
    assert result["recovered"] is True
    assert observed_lock_held == [True]
    assert not repair_marker(kb_dir).exists()
    assert store.bind().publication_id == published.publication_id
    assert store.bind().read("concepts/from-wal.md") == b"# From WAL\n"

    with open_database(kb_dir, read_only=True) as db:
        assert db.identity.kb_id


@pytest.mark.integration
def test_admin_refuses_missing_wal_with_uncheckpointed_publication(kb_dir):
    from ultrakb.storage.knowledge_store import KnowledgeStore

    with open_database(kb_dir) as db:
        identity = db.identity
        db.connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    store = KnowledgeStore(kb_dir, identity)
    initial = store.bind().publication_id
    published = store.publish(
        store.prepare_revision({"concepts/latest.md": b"# Latest\n"}, expected=initial)
    )
    assert published.publication_id != initial
    db_file = kb_dir / ".ultrakb" / "kb.sqlite"
    wal_file = Path(str(db_file) + "-wal")
    assert wal_file.stat().st_size > 0
    wal_file.unlink()
    Path(str(db_file) + "-shm").unlink()

    with TestClient(create_app()) as client:
        request = {"path": str(kb_dir)}
        report = client.post("/api/v1/admin/kb/diagnose", json=request).json()
        assert report["integrity_ok"] is True
        assert report["recoverable_wal_shm"] is False
        response = client.post(
            "/api/v1/admin/kb/recover", json={**request, "rebuild_wal_shm": True}
        )
    assert response.status_code == 409
    assert "WAL" in response.json()["detail"]
    assert not wal_file.exists()


@pytest.mark.integration
def test_application_diagnostics_and_retry_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    kb_dir = _make_kb(tmp_path, monkeypatch, "diag-kb")
    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    doc = tmp_path / "sample.md"
    doc.write_text("# Sample\nBody", encoding="utf-8")
    rev = CatalogStore(kb_dir, identity).admit(doc, source_key="sample")

    store = DiagnosticsStore(kb_dir, identity)
    store.record_diagnostic(
        rev.source_id,
        DiagnosticItem(
            code="page_deferred",
            severity=ValidationSeverity.SOFT_WARNING,
            stage=PipelineStage.COMPILING_PAGES.value,
            message="Deferred one concept page",
            target_path="concepts/alpha.md",
            recoverable=True,
            suggested_action=SuggestedAction.RETRY_PAGE.value,
        ),
        source_revision_id=rev.revision_id,
    )
    store.record_deferred_pages(rev.source_id, ["concepts/alpha.md", "entities/beta.md"])

    summary = read_source_diagnostics(kb_dir, rev.source_id)
    assert summary["storage_available"] is True
    assert summary["counts"]["soft_warning"] == 1
    assert summary["counts"]["deferred_pending"] == 2
    assert list_pending_deferred_pages(kb_dir, rev.source_id) == (
        "concepts/alpha.md",
        "entities/beta.md",
    )

    auto_plan = plan_source_page_retry(kb_dir, rev.source_id)
    assert auto_plan.mode == "retry_deferred_pages"
    assert auto_plan.deferred_matched == 2
    assert auto_plan.page_paths == ("concepts/alpha.md", "entities/beta.md")

    explicit_plan = plan_source_page_retry(kb_dir, rev.source_id, page_paths=["concepts/alpha.md"])
    assert explicit_plan.mode == "retry_deferred_pages"
    assert explicit_plan.deferred_matched == 1
    assert explicit_plan.page_paths == ("concepts/alpha.md",)

    full_plan = plan_source_page_retry(kb_dir, rev.source_id, full_source=True)
    assert full_plan.mode == "retry_source"
    assert full_plan.page_paths == ()
    assert (
        plan_source_page_retry(kb_dir, rev.source_id, page_paths=["concepts/stale.md"]).mode
        == "refresh_pages"
    )


@pytest.mark.integration
def test_validation_mode_propagates_from_import_local_through_task_manager_to_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    kb_dir = _make_kb(tmp_path, monkeypatch, "valmode-kb")
    doc = tmp_path / "strict-doc.md"
    doc.write_text("# Strict Doc\nBody", encoding="utf-8")

    bus = RuntimeEventBus()
    tm = TaskManager(history_dir=tmp_path / "tasks", event_bus=bus)
    captured_tasks: list[_Task] = []
    monkeypatch.setattr(TaskManager, "_start", lambda self, task: captured_tasks.append(task))
    app = build_sidecar_app(task_manager=tm, event_bus=bus)

    try:
        with TestClient(app) as client:
            resp = client.post(
                "/api/v1/runtime/tasks/import-local",
                json={
                    "kb": "valmode-kb",
                    "paths": [str(doc)],
                    "validation_mode": "strict",
                },
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["validation_mode"] == "strict"
            task_id = body["task_id"]
            assert tm.get_validation_mode(task_id) == "strict"
    finally:
        tm.shutdown(stop=True)
        tm.join(timeout=5.0)

    # Verify worker snapshot override applies both to existing and freshly captured snapshots
    snap = read_snapshot(kb_dir)
    assert snap.values()["effective"]["validation_mode"] == "lenient"
    overridden = _apply_validation_mode_override(snap, "strict")
    assert overridden.values()["effective"]["validation_mode"] == "strict"
    assert overridden.values()["sources"]["validation_mode"] == "task"

    # Verify run_unit passes overridden snapshot into _execute and on_snapshot
    ctx = mp.get_context("spawn")
    parent_conn, child_conn = ctx.Pipe()
    events_q = ctx.Queue(maxsize=32)
    observed_modes: list[str] = []

    def _fake_execute(request: Any, identity: Any, context: Any, prepared_dir: Any) -> Any:
        from ultrakb.runtime.records import UnitResult

        assert context.snapshot is not None
        observed_modes.append(context.snapshot.values()["effective"]["validation_mode"])
        return UnitResult("completed")

    import ultrakb.runtime.worker as worker_mod

    monkeypatch.setattr(worker_mod, "_execute", _fake_execute)
    monkeypatch.setattr(worker_mod, "HEARTBEAT_INTERVAL_SECONDS", 0.0)
    identity = UnitIdentity.create("a" * 32, 0, str(kb_dir.resolve()), ImportFile(str(doc)))
    run_unit(
        ImportFile(str(doc)),
        identity,
        snap,
        tmp_path / "receipts",
        child_conn,
        events_q,
        validation_mode="strict",
    )
    parent_conn.close()
    assert observed_modes == ["strict"]


@pytest.mark.integration
def test_worker_emits_diagnostic_page_completed_and_heartbeat_to_event_bus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    kb_dir = _make_kb(tmp_path, monkeypatch, "events-kb")
    bus = RuntimeEventBus()
    ctx = mp.get_context("spawn")
    parent_conn, child_conn = ctx.Pipe()
    events_q = ctx.Queue(maxsize=64)
    identity = UnitIdentity.create(
        "b" * 32, 0, str(kb_dir.resolve()), SavePage("concepts/demo", "Hello", "v1")
    )

    channel = WorkerChannel(child_conn, events_q, identity)
    try:
        # 1. Usage + compile_work triggers live page_completed
        channel.event(
            {
                "event": "usage",
                "data": {"input_cached": 20, "input_uncached": 100, "output": 45, "reasoning": 0},
            }
        )
        channel.event(
            {
                "event": "compile_work",
                "data": {
                    "stage": "compiling_pages",
                    "completed": 1,
                    "pending": 2,
                    "in_flight": 1,
                    "splits": 0,
                    "repairs": 0,
                },
            }
        )
        # 2. Structured diagnostic emission
        channel.telemetry.emit_diagnostic(
            DiagnosticItem(
                code="ghost_wikilinks_stripped",
                severity=ValidationSeverity.AUTO_REPAIRED,
                stage=PipelineStage.COMPILING_PAGES.value,
                message="Stripped unresolved wikilink",
                target_path="concepts/demo.md",
                repair_action="stripped_brackets",
            ),
            source_id="src-1",
        )

        # 3. Periodic heartbeat carrying live token/calls usage
        class _DummyExecutor:
            calls = 3

        class _DummyContext:
            executor = _DummyExecutor()
            storage_execution = None

        emitter = WorkerHeartbeatEmitter(
            channel.telemetry,
            _DummyContext(),
            kb_dir,
            stopped=channel.stopped,
            interval=0.03,
        )
        emitter.start()
        time.sleep(0.08)
        emitter.stop()

        # Drain through scheduler.drain_progress -> RuntimeEventBus
        tm = TaskManager(history_dir=tmp_path / "tm-hist", event_bus=bus)
        try:
            view = TaskView(
                "b" * 32,
                str(kb_dir.resolve()),
                "SavePage",
                "running",
                "compiling",
                1,
                (),
                False,
                False,
            )
            task = _Task(view=view)
            attempt = _Attempt(
                process=None, control=parent_conn, events=events_q, identity=identity
            )
            with tm._condition:
                drain_progress(tm, task, attempt)
        finally:
            tm.shutdown(stop=True)
            tm.join(timeout=5.0)
    finally:
        channel.stopped.set()
        child_conn.close()
        parent_conn.close()
        events_q.cancel_join_thread()
        events_q.close()

    history = bus.history(since_seq=0)
    event_types = {ev.type for ev in history}
    assert RuntimeEventType.UNIT_PAGE_COMPLETED in event_types
    assert RuntimeEventType.UNIT_DIAGNOSTIC in event_types
    assert RuntimeEventType.UNIT_HEARTBEAT in event_types

    page_ev = next(ev for ev in history if ev.type is RuntimeEventType.UNIT_PAGE_COMPLETED)
    assert page_ev.progress is not None
    assert page_ev.progress.current == 1
    assert page_ev.progress.total == 3

    diag_ev = next(ev for ev in history if ev.type is RuntimeEventType.UNIT_DIAGNOSTIC)
    assert diag_ev.diagnostic is not None
    assert diag_ev.diagnostic.code == "ghost_wikilinks_stripped"
    assert diag_ev.source_id == "src-1"

    hb_ev = next(ev for ev in history if ev.type is RuntimeEventType.UNIT_HEARTBEAT)
    assert hb_ev.usage is not None
    assert hb_ev.usage.prompt_tokens == 120
    assert hb_ev.usage.completion_tokens == 45
    assert hb_ev.usage.calls == 3


@pytest.mark.integration
def test_real_spawn_worker_publishes_page_completed_on_event_bus(kb_dir: Path, tmp_path: Path):
    from verification_data import publish_pages

    page = kb_dir / "wiki/concepts/attention.md"
    page.write_text("Original\n", encoding="utf-8")
    publish_pages(kb_dir, {"concepts/attention.md": b"Original\n"})
    original = read_page(kb_dir, "concepts/attention")

    bus = RuntimeEventBus()
    manager = TaskManager(history_dir=tmp_path / "spawn-hist", max_workers=1, event_bus=bus)
    try:
        task_id = manager.submit(
            kb_dir, [SavePage("concepts/attention", "Updated\n", original.version)]
        )
        result = manager.wait(task_id, timeout=30)
        assert result.state == "completed"
    finally:
        manager.shutdown(stop=True)
        manager.join(timeout=10.0)

    events = bus.history(since_seq=0, task_id=task_id)
    types = [ev.type for ev in events]
    assert RuntimeEventType.UNIT_PAGE_COMPLETED in types
    assert RuntimeEventType.UNIT_FINISHED in types


@pytest.mark.integration
def test_chat_outbox_queues_when_kb_busy_and_pending_dispatcher_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from stream_transport import StreamTransport
    from test_api import _seed_short

    from ultrakb.application.conversations import read_conversation

    kb_dir = _make_kb(tmp_path, monkeypatch, "busy-chat-kb")
    _seed_short(kb_dir)
    outbox = ChatOutbox(tmp_path / "outbox")
    bus = RuntimeEventBus()
    tm = TaskManager(history_dir=tmp_path / "tasks", event_bus=bus)
    dispatcher = PendingDispatcher(tm, poll_interval=60.0, chat_outbox=outbox)
    app = create_app(
        task_manager=tm,
        event_bus=bus,
        pending_dispatcher=dispatcher,
        chat_outbox=outbox,
    )

    recovered = None
    restarted = None
    try:
        with (
            TestClient(app) as client,
            StreamTransport([{"content": "First answer"}, {"content": "Second answer"}]) as service,
        ):
            (kb_dir / ".env").write_text(
                f"LLM_API_KEY=offline-test-key\nOPENAI_API_BASE={service.url}\n"
            )
            assert app.state.pending_dispatcher is dispatcher
            assert dispatcher.is_running is True

            # Simulate KB busy via TaskManager.has_work
            has_work = tm.has_work
            monkeypatch.setattr(tm, "has_work", lambda root: True)

            # Non-streaming chat returns 202 queued receipt without dropping message
            resp = client.post(
                "/api/v1/chat",
                json={
                    "kb": "busy-chat-kb",
                    "message": "Queued question 1",
                    "stream": False,
                    "answer_style": "concise",
                },
            )
            assert resp.status_code == 202, resp.text
            body = resp.json()
            assert body["status"] == "queued"
            assert body["queued"] is True
            assert body["submission_id"]
            assert body["session_id"]

            # Streaming chat also returns 202 SSE queued receipt
            stream_resp = client.post(
                "/api/v1/chat",
                json={"kb": "busy-chat-kb", "message": "Queued question 2", "stream": True},
            )
            assert stream_resp.status_code == 202, stream_resp.text
            assert "event: queued" in stream_resp.text
            assert "event: done" in stream_resp.text

            pending = outbox.list_pending(kb_dir)
            assert len(pending) == 2
            assert pending[0]["answer_style"] == "concise"
            assert pending[1].get("answer_style") is None
            assert {item["message"] for item in pending} == {
                "Queued question 1",
                "Queued question 2",
            }

            monkeypatch.setattr(tm, "has_work", has_work)
            dispatcher.stop()
            recovered = PendingDispatcher(tm, poll_interval=60.0, chat_outbox=outbox)
            recovered.start()
            assert recovered.roots == [kb_dir]
            first = recovered.poll_once()
            assert first is not None
            first_result = tm.wait(first, timeout=30)
            assert first_result.state == "completed", first_result
            assert len(outbox.list_pending(kb_dir)) == 2

            recovered.stop()
            restarted = PendingDispatcher(tm, poll_interval=60.0, chat_outbox=outbox)
            restarted.start()
            replay = restarted.poll_once()
            assert replay is not None
            replay_result = tm.wait(replay, timeout=30)
            assert replay_result.state == "completed", replay_result
            assert len(service.requests) == 1
            assert "Concise Direct" in json.dumps(service.requests[0], ensure_ascii=False)

            second = restarted.poll_once()
            assert second is not None
            second_result = tm.wait(second, timeout=30)
            assert second_result.state == "completed", second_result
            restarted.poll_once()
            assert outbox.list_pending(kb_dir) == []
            assert len(service.requests) == 2

            conv = read_conversation(kb_dir, body["session_id"])
            assert conv.turns == (("Queued question 1", "First answer"),)
            assert conv.incomplete == ()
            assert conv.submission_ids == (body["submission_id"],)
            events = bus.history(since_seq=0)
            assert any(
                event.type is RuntimeEventType.CHAT_FINAL
                and event.status == "completed"
                and event.session_id == body["session_id"]
                and event.payload == {"submission_id": body["submission_id"]}
                for event in events
            )

        # Exiting lifespan cleanly stops PendingDispatcher
        assert dispatcher.is_running is False
    finally:
        if recovered is not None:
            recovered.stop()
        if restarted is not None:
            restarted.stop()
        tm.shutdown(stop=True)
        tm.join(timeout=5.0)


@pytest.mark.integration
def test_watch_router_uses_native_watch_registry_and_publishes_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _make_kb(tmp_path, monkeypatch, "watch-native-kb")
    bus = RuntimeEventBus()
    tm = TaskManager(history_dir=tmp_path / "tasks", event_bus=bus)
    app = create_app(task_manager=tm, event_bus=bus)

    try:
        assert isinstance(app.state.watch_registry, NativeWatchRegistry)
        with TestClient(app) as client:
            started = client.post(
                "/api/v1/watch/start",
                json={"kb": "watch-native-kb", "debounce": 0.2},
            )
            assert started.status_code == 200, started.text
            assert started.json()["active"] is True
            assert len(app.state.watch_registry.watches()) == 1

            stopped = client.post("/api/v1/watch/stop", json={"kb": "watch-native-kb"})
            assert stopped.status_code == 200, stopped.text
            assert stopped.json()["active"] is False
            assert len(app.state.watch_registry.watches()) == 0

        watch_events = [
            ev for ev in bus.history(since_seq=0) if ev.type is RuntimeEventType.WATCH_UPDATED
        ]
        assert len(watch_events) >= 2
    finally:
        tm.shutdown(stop=True)
        tm.join(timeout=5.0)


@pytest.mark.unit
def test_skill_eval_application_use_case_and_query_renderer_decoupling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    kb_dir = _make_kb(tmp_path, monkeypatch, "eval-kb")
    skill_path = kb_dir / "output" / "skills" / "demo-skill"
    skill_path.mkdir(parents=True)
    (skill_path / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: Demo skill description\n---\n\n# Body\nContent.\n",
        encoding="utf-8",
    )

    from ultrakb.llm_execution import active_executor
    from ultrakb.skill import evaluator as ev_mod

    prompts = [
        ev_mod.EvalPrompt(question="Use demo?", expected="trigger"),
        ev_mod.EvalPrompt(question="Unrelated?", expected="no-trigger"),
    ]

    async def _fake_run_eval(*args: Any, model: str, **kwargs: Any) -> ev_mod.EvalResult:
        executor = active_executor()
        assert executor is not None and executor.bindings.model("answer") == model
        return ev_mod.assemble_eval_result(
            prompts,
            ["trigger", "no-trigger"],
            [("supported", "ok")],
        )

    monkeypatch.setattr(ev_mod, "run_eval", _fake_run_eval)
    outcome = evaluate_skill_sync(kb_dir, "demo-skill", eval_set=prompts)
    assert outcome.all_passed is True
    report = "\n".join(format_skill_eval_lines(outcome))
    assert "Trigger accuracy: 2/2 (100%)" in report
    assert "Body coverage:    1/1 (100%)" in report
    override = evaluate_skill_sync(kb_dir, "demo-skill", eval_set=prompts, model="openai/gpt-4o")
    assert override.model == "openai/gpt-4o" and override.all_passed

    # Query run_query with on_event callback produces zero stdout side effects
    from ultrakb.agent.query import run_query

    received: list[dict[str, Any]] = []
    answer = asyncio.run(
        run_query(
            "What is here?",
            kb_dir,
            "gpt-4o-mini",
            stream=True,
            on_event=received.append,
        )
    )
    assert answer
    assert capsys.readouterr().out == ""
    assert any(ev.get("event") == "final" for ev in received)

    # Unified bearer token validator
    ok, detail = validate_bearer_token("Bearer", "tok123", expected_token="tok123")
    assert ok is True and detail is None
    ok_bad, detail_bad = validate_bearer_token("Bearer", "wrong", expected_token="tok123")
    assert ok_bad is False and detail_bad == "Invalid bearer token."
    ok_missing, detail_missing = validate_bearer_token(None, None, expected_token="tok123")
    assert ok_missing is False and detail_missing == "Bearer token required."
