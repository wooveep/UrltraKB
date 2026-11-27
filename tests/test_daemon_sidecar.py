"""Tests for Sidecar daemon, RuntimeEventBus SSE, and Sidecar API routers."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from ultrakb import config
from ultrakb.application.knowledge_bases import initialize_kb
from ultrakb.config import register_kb_alias
from ultrakb.daemon import (
    ParentProcessMonitor,
    build_sidecar_app,
    is_process_alive,
    write_handshake_file,
)
from ultrakb.runtime.event_bus import RuntimeEventBus
from ultrakb.runtime.events import RUNTIME_EVENT_SCHEMA, RuntimeEventType
from ultrakb.runtime.tasks import TaskManager
from ultrakb.storage.database import open_database
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationSeverity,
)


def _make_kb(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str = "demo",
    *,
    directory_name: str | None = None,
) -> Path:
    global_dir = tmp_path / "global-cfg"
    monkeypatch.setattr(config, "GLOBAL_CONFIG_DIR", global_dir)
    monkeypatch.setattr(config, "GLOBAL_CONFIG_PATH", global_dir / "global.yaml")
    kb_dir = tmp_path / "kbs" / (directory_name or name)
    initialize_kb(kb_dir, seed_environment=False)
    register_kb_alias(name, kb_dir)
    return kb_dir


@pytest.mark.unit
def test_event_bus_ring_buffer_and_sse_resume():
    bus = RuntimeEventBus(capacity=3)
    e1 = bus.publish(RuntimeEventType.LOG_ENTRY, kb_id="kb1", level="info", message="one")
    e2 = bus.publish(RuntimeEventType.LOG_ENTRY, kb_id="kb1", level="info", message="two")
    e3 = bus.publish(RuntimeEventType.LOG_ENTRY, kb_id="kb2", level="warning", message="three")
    e4 = bus.publish_diagnostic(
        DiagnosticItem(
            code="ghost_wikilinks_stripped",
            severity=ValidationSeverity.AUTO_REPAIRED,
            stage=PipelineStage.COMPILING_PAGES.value,
            message="自动剥离未定义双链",
            repair_action="stripped_brackets",
            recoverable=False,
            suggested_action=SuggestedAction.NONE.value,
        ),
        kb_id="kb1",
        task_id="t1",
        source_id="s1",
    )

    assert [e1.seq, e2.seq, e3.seq, e4.seq] == [1, 2, 3, 4]
    # Capacity 3 evicts seq=1
    assert [ev.seq for ev in bus.history(since_seq=0)] == [2, 3, 4]
    assert e4.to_wire_dict()["schema"] == RUNTIME_EVENT_SCHEMA
    assert "event: unit.diagnostic" in e4.to_sse_payload()

    async def _collect() -> list[int]:
        collected: list[int] = []
        stream = bus.subscribe(last_event_id="2", kb_id="kb1", heartbeat_seconds=0.1)
        try:
            async for item in stream:
                if item is None:
                    break
                collected.append(item.seq)
                if len(collected) == 1:
                    bus.publish(
                        RuntimeEventType.LOG_ENTRY, kb_id="kb1", level="info", message="five"
                    )
                elif len(collected) == 2:
                    break
        finally:
            await stream.aclose()
        return collected

    assert asyncio.run(_collect()) == [4, 5]


@pytest.mark.unit
def test_parent_process_monitor_triggers_on_exit():
    triggered = []
    checks = iter([True, True, False])
    monitor = ParentProcessMonitor(
        parent_pid=999999,
        on_parent_exit=lambda: triggered.append("exited"),
        poll_interval=0.02,
        alive_check=lambda _pid: next(checks, False),
    )
    monitor.start()
    deadline = time.monotonic() + 2.0
    while not triggered and time.monotonic() < deadline:
        time.sleep(0.02)
    monitor.stop()
    assert triggered == ["exited"]


@pytest.mark.unit
def test_runtime_outbox_and_task_status_and_retired_desktop():
    import importlib.util

    from ultrakb.runtime.chat_outbox import ChatOutbox
    from ultrakb.runtime.pending_control import PendingDispatcher
    from ultrakb.runtime.task_actions import requests_for
    from ultrakb.runtime.task_status import STATES, detail_text, stage_text

    assert ChatOutbox is not None
    assert PendingDispatcher is not None
    assert callable(requests_for)
    assert callable(detail_text)
    assert callable(stage_text)
    assert "running" in STATES
    assert importlib.util.find_spec("ultrakb.desktop") is None
    assert importlib.util.find_spec("ultrakb.rendering") is None


@pytest.mark.integration
def test_sidecar_auth_runtime_routes_sse_and_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    kb_dir = _make_kb(tmp_path, monkeypatch, "sidecar-kb", directory_name="disk-directory")
    token = "test-secret-sidecar-token-256bit"
    monkeypatch.setenv("ULTRAKB_API_TOKEN", token)
    headers = {"Authorization": f"Bearer {token}"}

    bus = RuntimeEventBus()
    tm = TaskManager(history_dir=tmp_path / "task-history", event_bus=bus)
    shutdown_modes: list[str] = []
    app = build_sidecar_app(
        task_manager=tm,
        event_bus=bus,
        shutdown_callback=shutdown_modes.append,
        api_token=token,
    )

    try:
        with TestClient(app) as client:
            # Health works without token and with token
            assert client.get("/api/v1/health").status_code == 200
            assert client.get("/api/v1/health", headers=headers).json()["status"] == "ok"

            # Protected routes reject missing/invalid token
            assert client.get("/api/v1/runtime/tasks").status_code == 401
            frame = client.get("/api/v1/deck-preview-frame")
            assert frame.status_code == 200
            assert frame.headers["content-security-policy"].startswith(
                "sandbox allow-scripts; default-src 'none';"
            )
            assert (
                client.get("/api/v1/deck/example", params={"kb": "sidecar-kb"}).status_code == 401
            )
            assert (
                client.get(
                    "/api/v1/runtime/tasks",
                    headers={"Authorization": "Bearer wrong-token"},
                ).status_code
                == 401
            )

            # Submit local zero-copy import (file + skipped unsupported file)
            sample_dir = tmp_path / "docs"
            sample_dir.mkdir()
            md_file = sample_dir / "note.md"
            md_file.write_text("# Hello\nContent", encoding="utf-8")
            ignored_file = sample_dir / "ignore.bin"
            ignored_file.write_bytes(b"\x00\x01")

            # Prevent worker from executing real LLM calls by stopping immediately after submit
            monkeypatch.setattr("ultrakb.runtime.tasks.TaskManager._start", lambda self, task: None)
            resp = client.post(
                "/api/v1/runtime/tasks/import-local",
                headers=headers,
                json={
                    "kb": "sidecar-kb",
                    "paths": [str(sample_dir), str(tmp_path / "missing.pdf")],
                    "urls": ["https://example.com/article"],
                },
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["submitted_count"] == 2
            assert len(body["skipped_paths"]) == 1
            task_id = body["task_id"]

            # List and get task
            list_resp = client.get(
                "/api/v1/runtime/tasks", params={"kb": "sidecar-kb"}, headers=headers
            )
            assert list_resp.status_code == 200
            assert any(t["id"] == task_id for t in list_resp.json()["tasks"])

            detail_resp = client.get(f"/api/v1/runtime/tasks/{task_id}", headers=headers)
            assert detail_resp.status_code == 200
            assert detail_resp.json()["id"] == task_id
            assert detail_resp.json()["kb"] == "sidecar-kb"

            from ultrakb.runtime.records import UnitResult
            from ultrakb.runtime.scheduler import emit_unit_finished

            emit_unit_finished(bus, tm.get(task_id), UnitResult("completed", source_id="src123"))
            (finished,) = (
                event
                for event in bus.history(since_seq=0)
                if event.type == RuntimeEventType.UNIT_FINISHED
            )
            assert finished.kb_id == "sidecar-kb"

            # Stop task
            stop_resp = client.post(f"/api/v1/runtime/tasks/{task_id}/stop", headers=headers)
            assert stop_resp.status_code == 200
            assert stop_resp.json()["state"] == "stopped"

            # Diagnostics endpoint gracefully returns empty list when table/store absent
            diag_resp = client.get(
                "/api/v1/runtime/sources/src123/diagnostics",
                params={"kb": finished.kb_id},
                headers=headers,
            )
            assert diag_resp.status_code == 200
            assert diag_resp.json()["diagnostics"] == []
            assert diag_resp.json()["deferred_pages"] == []

            # Retry source pages submits RetrySource / RefreshKnowledge
            retry_src = client.post(
                "/api/v1/runtime/sources/0123456789abcdef0123456789abcdef/retry-pages",
                headers=headers,
                json={
                    "kb": "sidecar-kb",
                    "page_paths": ["concepts/alpha.md"],
                },
            )
            assert retry_src.status_code == 200, retry_src.text
            assert retry_src.json()["mode"] == "refresh_pages"

            # SSE replay via Last-Event-ID
            ev1 = bus.publish(
                RuntimeEventType.LOG_ENTRY, kb_id="sidecar-kb", level="info", message="m1"
            )
            ev2 = bus.publish(
                RuntimeEventType.LOG_ENTRY, kb_id="sidecar-kb", level="info", message="m2"
            )
            sse_resp = client.get(
                "/api/v1/runtime/events",
                params={"max_events": 1, "timeout_seconds": 1.0},
                headers={**headers, "Last-Event-ID": str(ev1.seq)},
            )
            assert sse_resp.status_code == 200
            assert f"id: {ev2.seq}" in sse_resp.text
            assert '"schema":"ultrakb.runtime.event.v1"' in sse_resp.text

            # Shutdown endpoint
            sd_resp = client.post(
                "/api/v1/runtime/shutdown",
                headers=headers,
                json={"mode": "stop"},
            )
            assert sd_resp.status_code == 200
            assert sd_resp.json() == {"status": "shutting_down", "mode": "stop"}
            assert shutdown_modes == ["stop"]
    finally:
        tm.shutdown(stop=True)
        tm.join(timeout=5.0)

    # Verify diagnostics endpoint reads persisted DiagnosticsStore records on schema v41
    from ultrakb.api_runtime_router import _read_source_diagnostics
    from ultrakb.storage.catalog_store import CatalogStore
    from ultrakb.storage.diagnostics_store import DiagnosticsStore

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    doc_file = tmp_path / "diag-doc.md"
    doc_file.write_text("# Diag Doc\nBody", encoding="utf-8")
    rev = CatalogStore(kb_dir, identity).admit(doc_file, source_key="diag-doc")
    store = DiagnosticsStore(kb_dir, identity)
    store.record_diagnostic(
        rev.source_id,
        DiagnosticItem(
            code="ghost_wikilinks_stripped",
            severity=ValidationSeverity.AUTO_REPAIRED,
            stage=PipelineStage.COMPILING_PAGES.value,
            message="已修复",
            repair_action="stripped_brackets",
            recoverable=False,
            suggested_action=SuggestedAction.NONE.value,
        ),
        source_revision_id=rev.revision_id,
    )

    diag_data = _read_source_diagnostics(kb_dir, rev.source_id)
    assert diag_data["storage_available"] is True
    assert len(diag_data["diagnostics"]) == 1
    assert diag_data["diagnostics"][0]["code"] == "ghost_wikilinks_stripped"
    assert diag_data["counts"]["auto_repaired"] == 1


@pytest.mark.integration
@pytest.mark.parametrize("provider_id", ["docling_local", "docling_serve", "mineru_api"])
def test_parser_api_rejects_retired_provider(tmp_path, monkeypatch, provider_id):
    monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
    app = build_sidecar_app(task_history_dir=tmp_path / "tasks")
    endpoint = "http://retired.test"

    with TestClient(app) as client:
        selection = client.put("/api/v1/parsers/providers", json={"parser_provider": provider_id})
        assert selection.status_code == 400
        assert provider_id in selection.json()["detail"]

        settings = client.put(
            "/api/v1/parsers/providers",
            json={"providers": {provider_id: {"endpoint": endpoint}}},
        )
        assert settings.status_code == 400
        assert provider_id in settings.json()["detail"]

        probe = client.post(
            "/api/v1/parsers/probe",
            json={
                "provider_id": provider_id,
                "endpoint": endpoint,
            },
        )
        assert probe.status_code == 404

    assert not config.GLOBAL_CONFIG_PATH.exists()


@pytest.mark.integration
def test_connections_parsers_validation_and_admin_wal_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    kb_dir = _make_kb(tmp_path, monkeypatch, "admin-kb")
    monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
    app = build_sidecar_app(task_history_dir=tmp_path / "tasks")

    with TestClient(app) as client:
        # Connections status & templates
        st = client.get("/api/v1/connections/status", params={"kb": "admin-kb"})
        assert st.status_code == 200
        assert "state" in st.json()

        tpl = client.get("/api/v1/connections/templates")
        assert tpl.status_code == 200
        assert len(tpl.json()["templates"]) >= 3

        # Validation mode defaults to lenient, supports global + per-KB switch
        v_get = client.get("/api/v1/settings/validation", params={"kb": "admin-kb"})
        assert v_get.status_code == 200
        assert v_get.json()["mode"] == "lenient"
        assert v_get.json()["policy"]["allow_partial_publish"] is True

        v_put = client.put(
            "/api/v1/settings/validation",
            json={"kb": "admin-kb", "mode": "strict"},
        )
        assert v_put.status_code == 200
        assert v_put.json()["mode"] == "strict"
        assert v_put.json()["source"] == "kb"
        assert v_put.json()["policy"]["allow_partial_publish"] is False

        # Parser providers listing & probe
        p_get = client.get("/api/v1/parsers/providers", params={"kb": "admin-kb"})
        assert p_get.status_code == 200
        assert p_get.json()["active_provider"] == "builtin_light"
        provider_ids = {p["provider_id"] for p in p_get.json()["providers"]}
        assert {
            "builtin_light",
            "local_libreoffice",
            "rapidocr_local",
            "vlm_ocr",
        } == provider_ids

        p_probe = client.post(
            "/api/v1/parsers/probe",
            json={"provider_id": "builtin_light"},
        )
        assert p_probe.status_code == 200
        assert p_probe.json()["available"] is True

        # Citations extract helper
        c_ext = client.post(
            "/api/v1/admin/citations/extract",
            json={"markdown": "See [[concepts/attention]] and [paper](sources/paper.md)."},
        )
        assert c_ext.status_code == 200
        assert len(c_ext.json()["targets"]) == 2

        # Preserve the WAL while simulating a copy that omits its shared-memory index.
        db_file = kb_dir / ".ultrakb" / "kb.sqlite"
        assert Path(str(db_file) + "-wal").is_file()
        Path(str(db_file) + "-shm").unlink(missing_ok=True)

        diag = client.post("/api/v1/admin/kb/diagnose", json={"path": str(kb_dir)})
        assert diag.status_code == 200
        diag_body = diag.json()
        assert diag_body["missing_wal_shm"] is True
        assert diag_body["recoverable_wal_shm"] is True
        assert diag_body["integrity_ok"] is True

        rec = client.post(
            "/api/v1/admin/kb/recover",
            json={"path": str(kb_dir), "rebuild_wal_shm": True, "run_repair": True},
        )
        assert rec.status_code == 200, rec.text
        assert rec.json()["wal_shm_rebuilt"] is True
        assert rec.json()["recovered"] is True

        # DB is now openable via strict open_database
        with open_database(kb_dir, read_only=True) as db:
            assert db.identity.kb_id


@pytest.mark.integration
def test_daemon_cli_handshake_auth_and_graceful_shutdown(tmp_path: Path):
    handshake_file = tmp_path / "handshake.json"
    history_dir = tmp_path / "daemon-tasks"
    token = "cli-integration-token-abcdef0123456789"

    env = {
        **os.environ,
        "ULTRAKB_API_TOKEN": token,
        "ULTRAKB_CONFIG_DIR": str(tmp_path / "cfg"),
    }
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "ultrakb.daemon",
            "--host",
            "127.0.0.1",
            "--port",
            "0",
            "--handshake-file",
            str(handshake_file),
            "--parent-pid",
            str(os.getpid()),
            "--history-dir",
            str(history_dir),
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 15.0
        while not handshake_file.exists() and time.monotonic() < deadline:
            if proc.poll() is not None:
                _, stderr = proc.communicate(timeout=2)
                pytest.fail(f"Daemon exited early ({proc.returncode}): {stderr}")
            time.sleep(0.05)
        assert handshake_file.exists(), "Handshake file was not written in time"

        handshake = json.loads(handshake_file.read_text(encoding="utf-8"))
        # A Windows virtualenv can start CPython through a redirector process.
        assert is_process_alive(handshake["pid"])
        if sys.platform != "win32":
            assert handshake["pid"] == proc.pid
        assert isinstance(handshake["port"], int) and handshake["port"] > 0
        assert handshake["version"]

        base_url = f"http://127.0.0.1:{handshake['port']}"
        with httpx.Client(timeout=5.0) as client:
            assert client.get(f"{base_url}/api/v1/health").status_code == 200
            assert client.get(f"{base_url}/api/v1/runtime/tasks").status_code == 401
            ok_tasks = client.get(
                f"{base_url}/api/v1/runtime/tasks",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert ok_tasks.status_code == 200

            sd = client.post(
                f"{base_url}/api/v1/runtime/shutdown",
                headers={"Authorization": f"Bearer {token}"},
                json={"mode": "stop"},
            )
            assert sd.status_code == 200

        assert proc.wait(timeout=10.0) == 0
        assert not is_process_alive(handshake["pid"])
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5.0)


@pytest.mark.unit
def test_write_handshake_file_atomic(tmp_path: Path):
    target = tmp_path / "nested" / "handshake.json"
    payload = write_handshake_file(target, port=43210, pid=1234, version="2.0.0")
    assert payload["port"] == 43210
    saved = json.loads(target.read_text(encoding="utf-8"))
    assert saved["pid"] == 1234
    assert saved["version"] == "2.0.0"


@pytest.mark.integration
def test_sidecar_allows_tauri_cors_origins_and_open_existing_kb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from ultrakb import config as cfg

    monkeypatch.delenv("ULTRAKB_CORS_ORIGINS", raising=False)
    monkeypatch.setattr(cfg, "GLOBAL_CONFIG_DIR", tmp_path / "global-cfg")
    monkeypatch.setattr(cfg, "GLOBAL_CONFIG_PATH", tmp_path / "global-cfg" / "global.yaml")
    monkeypatch.setattr(cfg, "GLOBAL_CONFIG_LOCK_PATH", tmp_path / "global-cfg" / "global.lock")
    token = "tauri-cors-token-0123456789abcdef"
    app = build_sidecar_app(task_history_dir=tmp_path / "tasks", api_token=token)

    with TestClient(app) as client:
        for origin in (
            "http://127.0.0.1:1420",
            "http://localhost:1420",
            "tauri://localhost",
            "http://tauri.localhost",
            "https://tauri.localhost",
        ):
            preflight = client.options(
                "/api/v1/init",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "authorization,content-type",
                },
            )
            assert preflight.status_code == 200, (origin, preflight.text)
            assert preflight.headers.get("access-control-allow-origin") == origin

            # Even 401 unauthorized carries CORS headers so the desktop UI sees a real 401
            unauth = client.get("/api/v1/kbs", headers={"Origin": origin})
            assert unauth.status_code == 401
            assert unauth.headers.get("access-control-allow-origin") == origin

        headers = {
            "Origin": "http://127.0.0.1:1420",
            "Authorization": f"Bearer {token}",
        }
        target_dir = tmp_path / "my-local-kb"
        created = client.post(
            "/api/v1/init",
            headers=headers,
            json={"kb": "my-local-kb", "path": str(target_dir), "open_existing": True},
        )
        assert created.status_code == 200, created.text
        assert created.headers.get("access-control-allow-origin") == "http://127.0.0.1:1420"
        assert created.json()["created"] is True

        # Default open_existing=False still rejects an existing KB with 400
        dup_fail = client.post(
            "/api/v1/init",
            headers=headers,
            json={"kb": "my-local-kb", "path": str(target_dir)},
        )
        assert dup_fail.status_code == 400

        # open_existing=True re-opens and registers the existing KB cleanly
        reopened = client.post(
            "/api/v1/init",
            headers=headers,
            json={"kb": "my-local-kb-alias", "path": str(target_dir), "open_existing": True},
        )
        assert reopened.status_code == 200, reopened.text
        assert reopened.json()["created"] is False

        # Global model config PATCH also succeeds with Tauri origin
        patched = client.patch(
            "/api/v1/config",
            headers=headers,
            json={
                "config": {"model": "deepseek/deepseek-chat", "language": "zh-CN"},
                "openai_api_base": "https://api.deepseek.com/v1",
                "api_key": "sk-test-local-only",
            },
        )
        assert patched.status_code == 200, patched.text
        assert patched.headers.get("access-control-allow-origin") == "http://127.0.0.1:1420"
        assert patched.json()["has_api_key"] is True


def test_chat_stream_error_preserves_storage_format_details(monkeypatch, tmp_path):
    """SSE chat stream and scope resolution preserve actionable StorageFormatError details."""
    import asyncio

    from fastapi import HTTPException

    from ultrakb.api_helpers import _answer_stream
    from ultrakb.api_views import resolve_api_scope
    from ultrakb.application.storage_conversations import _failed
    from ultrakb.storage.database import StorageFormatError

    err = StorageFormatError("Active WAL coordination is missing; restore a verified backup")
    failed = _failed(err, "", "sess-1", 0, "prepare context")
    assert failed.status == "failed"
    assert failed.reason_code == "StorageFormatError"
    assert "Active WAL coordination is missing" in (failed.error or "")

    class _FakeRequest:
        async def is_disconnected(self) -> bool:
            return False

    async def _op(_context):
        return failed

    async def _collect():
        frames = []
        async for chunk in _answer_stream(_op, _FakeRequest()):
            frames.append(chunk)
        return frames

    frames = asyncio.run(_collect())
    error_frames = [f for f in frames if f.startswith("event: error\n")]
    assert len(error_frames) == 1
    payload = json.loads(error_frames[0].split("data: ", 1)[1])
    assert payload["code"] == "StorageFormatError"
    assert payload["status"] == "failed"
    assert "Active WAL coordination is missing" in payload["message"]

    monkeypatch.setattr(
        "ultrakb.api_views.view_scope",
        lambda *_a, **_kw: (_ for _ in ()).throw(err),
    )
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(resolve_api_scope(tmp_path, "legacy"))
    assert exc_info.value.status_code == 503
    assert "StorageFormatError" in str(exc_info.value.detail)
