"""Tests for the watch REST endpoints (lifecycle + SSE), isolated per app.

Exercises the native watch and worker with input that needs no model calls.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient

from ultrakb.api import create_app


def _client(monkeypatch, token: str | None = "secret") -> TestClient:
    if token is None:
        monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
    else:
        monkeypatch.setenv("ULTRAKB_API_TOKEN", token)
    return TestClient(create_app())


def _auth(token: str = "secret") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _use_named_kb(monkeypatch, kb_dir, name: str = "test-kb") -> str:
    def resolve(kb):
        assert kb == name
        return kb_dir

    monkeypatch.setattr("ultrakb.api_helpers.resolve_kb_alias", resolve)
    return name


def _events_from_sse(text: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for block in text.strip().split("\n\n"):
        lines = block.splitlines()
        if not lines:
            continue
        event = lines[0].removeprefix("event: ")
        data = json.loads(lines[1].removeprefix("data: "))
        events.append({"event": event, "data": data})
    return events


def test_watch_endpoints_require_token(monkeypatch, kb_dir):
    """Auth is opt-in, but once ULTRAKB_API_TOKEN is set the watch endpoints
    reject unauthenticated requests (401 at the dependency, before any watcher
    side effects)."""
    client = _client(monkeypatch, token="secret")
    kb = _use_named_kb(monkeypatch, kb_dir)
    for method, path in (
        ("post", "/api/v1/watch/start"),
        ("post", "/api/v1/watch/status"),
    ):
        resp = getattr(client, method)(path, json={"kb": kb})  # no auth header
        assert resp.status_code == 401
    resp = client.get("/api/v1/watch/events", params={"kb": kb})  # no auth header
    assert resp.status_code == 401


def test_watch_start_status_stop_lifecycle(monkeypatch, kb_dir):
    client = _client(monkeypatch)
    kb = _use_named_kb(monkeypatch, kb_dir)

    started = client.post("/api/v1/watch/start", json={"kb": kb}, headers=_auth())
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["active"] is True
    assert body["kb"] == kb
    assert body["raw_dir"].endswith("raw")
    assert body["debounce"] == 2.0

    status = client.post("/api/v1/watch/status", json={"kb": kb}, headers=_auth())
    assert status.status_code == 200
    assert status.json()["active"] is True

    stopped = client.post("/api/v1/watch/stop", json={"kb": kb}, headers=_auth())
    assert stopped.status_code == 200
    stop_body = stopped.json()
    assert stop_body["kb"] == kb
    assert stop_body["active"] is False

    status2 = client.post("/api/v1/watch/status", json={"kb": kb}, headers=_auth())
    assert status2.status_code == 200
    assert status2.json()["active"] is False


def test_watch_start_is_idempotent(monkeypatch, kb_dir):
    client = _client(monkeypatch)
    kb = _use_named_kb(monkeypatch, kb_dir)

    first = client.post("/api/v1/watch/start", json={"kb": kb}, headers=_auth())
    second = client.post("/api/v1/watch/start", json={"kb": kb}, headers=_auth())
    assert first.status_code == 200 and second.status_code == 200
    assert first.json() == second.json()
    client.post("/api/v1/watch/stop", json={"kb": kb}, headers=_auth())


def test_watch_restart_keeps_the_new_subscription_when_the_old_stop_returns(
    monkeypatch, kb_dir, tmp_path
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from ultrakb.api_watch_router import SidecarWatchCoordinator
    from ultrakb.runtime.tasks import TaskManager

    manager = TaskManager(history_dir=tmp_path / "tasks")
    coordinator = SidecarWatchCoordinator(lambda: manager)
    stopped, release = Event(), Event()
    try:
        original = coordinator.start("test-kb", kb_dir, debounce=0.1)

        join = original.watch.join

        def pause_after_join(timeout=None):
            joined = join(timeout)
            if joined and timeout == 5.0:
                stopped.set()
                assert release.wait(5)
            return joined

        monkeypatch.setattr(original.watch, "join", pause_after_join)
        with ThreadPoolExecutor(max_workers=1) as executor:
            stopping = executor.submit(coordinator.stop, "test-kb")
            try:
                assert stopped.wait(5)
                replacement = coordinator.start("test-kb", kb_dir, debounce=0.1)
                assert replacement is not original
            finally:
                release.set()
            assert stopping.result(timeout=5)

        assert coordinator.get("test-kb") is replacement
        assert coordinator.stop("test-kb")
    finally:
        coordinator.stop_all()
        manager.shutdown(stop=True)
        assert manager.join(5)


def test_terminal_task_cannot_increment_replacement_watch(kb_dir):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, current_thread
    from types import SimpleNamespace

    from ultrakb.api_watch_router import SidecarWatchCoordinator

    tracked, finishing, release = Event(), Event(), Event()
    root_label = str(kb_dir)

    class TerminalView:
        state = "completed"
        kb_dir = root_label
        error = None

        @property
        def results(self):
            finishing.set()
            assert release.wait(5)
            return ()

    class Manager:
        def submit(self, *_args, **_kwargs):
            return "watch-task"

        def get(self, _task_id):
            if current_thread().name.startswith("watch-status"):
                return TerminalView()
            tracked.set()
            return SimpleNamespace(state="running")

    manager = Manager()
    coordinator = SidecarWatchCoordinator(lambda: manager)
    source = kb_dir / "raw" / "one.md"
    try:
        coordinator.start("test-kb", kb_dir, debounce=0.1)
        source.write_text("A synthetic watched file", encoding="utf-8")
        assert tracked.wait(5)
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="watch-status") as pool:
            reading = pool.submit(coordinator.status, "test-kb")
            try:
                assert finishing.wait(5)
                assert coordinator.stop("test-kb")
                source.unlink()
                coordinator.start("test-kb", kb_dir, debounce=0.1)
            finally:
                release.set()
            assert reading.result(timeout=5)
        current = coordinator.status("test-kb")
        assert current["active"]
        assert current["counters"] == {"added": 0, "skipped": 0, "failed": 0}
        assert current["recent_events"] == []
    finally:
        coordinator.stop_all()


def test_watch_stop_unknown_returns_404(monkeypatch, kb_dir):
    client = _client(monkeypatch)
    kb = _use_named_kb(monkeypatch, kb_dir)

    resp = client.post("/api/v1/watch/stop", json={"kb": kb}, headers=_auth())
    assert resp.status_code == 404
    assert "No active watcher" in resp.json()["detail"]


def test_watch_start_rejects_invalid_debounce(monkeypatch, kb_dir):
    client = _client(monkeypatch)
    kb = _use_named_kb(monkeypatch, kb_dir)

    resp = client.post("/api/v1/watch/start", json={"kb": kb, "debounce": 0}, headers=_auth())
    assert resp.status_code == 422


def test_watch_events_stream_file_done_and_persisted_source_after_drop(
    monkeypatch, kb_dir, tmp_path
):
    from test_pluggable_parsers import _create_scan_only_pdf

    from ultrakb.runtime.event_bus import RuntimeEventBus
    from ultrakb.runtime.events import RuntimeEventType
    from ultrakb.runtime.tasks import TaskManager

    kb = _use_named_kb(monkeypatch, kb_dir)
    monkeypatch.setenv("ULTRAKB_API_TOKEN", "secret")
    bus = RuntimeEventBus()
    manager = TaskManager(history_dir=tmp_path / "tasks", event_bus=bus)
    try:
        with TestClient(create_app(task_manager=manager, event_bus=bus)) as client:
            request = {"kb": kb, "debounce": 0.1}
            started = client.post("/api/v1/watch/start", json=request, headers=_auth())
            assert started.status_code == 200
            _create_scan_only_pdf(kb_dir / "raw" / "dropped.pdf")
            resp = client.get(
                "/api/v1/watch/events",
                params={"kb": kb, "max_events": 2, "timeout_seconds": 20},
                headers=_auth(),
            )
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            events = _events_from_sse(resp.text)
            assert [event["event"] for event in events] == [
                "start",
                "file_start",
                "file_done",
                "done",
            ]
            completed = events[2]["data"]
            task_id = completed["task_id"]
            source_id = completed["source_id"]
            assert source_id
            detail = client.get(f"/api/v1/runtime/tasks/{task_id}", headers=_auth()).json()
            assert detail["results"][0]["source_id"] == source_id
            terminal = [
                event
                for event in bus.history(since_seq=0, task_id=task_id)
                if event.type == RuntimeEventType.UNIT_FINISHED
            ]
            assert [event.source_id for event in terminal] == [source_id]
    finally:
        manager.shutdown(stop=True)
        assert manager.join(10)


def test_watch_events_inactive_returns_error(monkeypatch, kb_dir):
    client = _client(monkeypatch)
    kb = _use_named_kb(monkeypatch, kb_dir)

    resp = client.get("/api/v1/watch/events", params={"kb": kb, "max_events": 1}, headers=_auth())
    events = _events_from_sse(resp.text)
    assert events[0]["event"] == "start"
    assert events[0]["data"]["active"] is False
    assert any(e["event"] == "error" for e in events)
    assert events[-1]["event"] == "done"


def test_watch_events_disconnect_terminates(monkeypatch, kb_dir):
    """The SSE stream must terminate when the client disconnects."""
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    from ultrakb.api_helpers import _stream_watch_events
    from ultrakb.watch_service import WatchRegistry

    reg = WatchRegistry()
    reg.start("t", kb_dir, debounce=0.1)
    try:
        fake_request = MagicMock()
        fake_request.is_disconnected = AsyncMock(return_value=True)

        async def collect():
            events = []
            async for chunk in _stream_watch_events(reg, "t", None, None, fake_request):
                events.append(chunk)
            return events

        result = asyncio.run(collect())
        # With is_disconnected=True, the stream yields start then immediately
        # returns (done is NOT emitted because we return before the final yield,
        # but the generator is exhausted so collect() finishes).
        assert len(result) >= 1  # at least the start event
        reg.stop("t")
    finally:
        reg.stop("t")


def test_watch_events_default_timeout_terminates(monkeypatch, kb_dir):
    """With max_events and timeout_seconds both None, the stream must use the
    default _WATCH_SSE_TIMEOUT cap instead of running indefinitely."""
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    from ultrakb.api_helpers import _stream_watch_events
    from ultrakb.watch_service import WatchRegistry

    monkeypatch.setattr("ultrakb.api_watch_events._WATCH_SSE_TIMEOUT", 0.05)

    reg = WatchRegistry()
    reg.start("t", kb_dir, debounce=0.1)
    try:
        fake_request = MagicMock()
        fake_request.is_disconnected = AsyncMock(return_value=False)

        async def collect():
            events = []
            async for chunk in _stream_watch_events(reg, "t", None, None, fake_request):
                events.append(chunk)
            return events

        result = asyncio.run(collect())
        # Stream must terminate on its own (not hang) and emit done.
        joined = "\n".join(result)
        assert "event: done" in joined
    finally:
        reg.stop("t")
