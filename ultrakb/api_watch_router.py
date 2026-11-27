"""Watch lifecycle and watch SSE endpoints unified onto :class:`NativeWatchRegistry`."""

from __future__ import annotations

import asyncio
import os
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from ultrakb.api_helpers import _sse, require_bearer_token, resolve_kb
from ultrakb.api_models import KbRequest, WatchStartRequest, WatchStatusResponse
from ultrakb.runtime.event_bus import RuntimeEventBus
from ultrakb.runtime.events import RuntimeEventType
from ultrakb.runtime.pending_control import PendingDispatcher
from ultrakb.runtime.records import TERMINAL, TaskView
from ultrakb.runtime.requests import ImportFile, UnitRequest
from ultrakb.runtime.tasks import TaskManager
from ultrakb.runtime.watch import NativeWatch, NativeWatchRegistry

_MAX_WATCH_EVENTS = int(os.environ.get("ULTRAKB_WATCH_MAX_EVENTS", "200"))
_WATCH_SSE_TIMEOUT = float(os.environ.get("ULTRAKB_WATCH_SSE_TIMEOUT", "300"))


@dataclass
class _WatchedEntry:
    kb: str
    kb_dir: Path
    raw_dir: Path
    debounce: float
    started_at: float
    watch: NativeWatch
    events: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=_MAX_WATCH_EVENTS))
    counters: dict[str, int] = field(
        default_factory=lambda: {"added": 0, "skipped": 0, "failed": 0}
    )
    seq: int = 0
    tracked_tasks: dict[str, str] = field(default_factory=dict)
    stopping: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def append_locked(self, event: str, data: dict[str, Any]) -> None:
        self.seq += 1
        self.events.append({"seq": self.seq, "ts": time.time(), "event": event, "data": data})


class _WatchTaskBridge:
    """TaskManager facade bound to :class:`NativeWatchRegistry` for watch telemetry."""

    def __init__(
        self,
        get_task_manager: Callable[[], TaskManager],
        coordinator: SidecarWatchCoordinator,
    ) -> None:
        self._get_task_manager = get_task_manager
        self._coordinator = coordinator

    def submit(self, kb_dir: Path, requests: Sequence[UnitRequest], **kwargs: Any) -> str:
        root = kb_dir.expanduser().resolve()
        source_path = (
            requests[0].source if requests and isinstance(requests[0], ImportFile) else str(root)
        )
        entry = self._coordinator._entry_for_root(root)
        if entry is not None:
            self._coordinator._record_file_start(entry, source_path)

        manager = self._get_task_manager()
        task_id = manager.submit(root, requests, **kwargs)
        if entry is not None:
            self._coordinator._track_task(entry, task_id, source_path)
        return task_id

    def get(self, task_id: str) -> TaskView:
        view = self.read_task(task_id)
        self._coordinator._sync_task_view(task_id, view)
        return view

    def read_task(self, task_id: str) -> TaskView:
        return self._get_task_manager().get(task_id)

    def release_input_wait(self, task_id: str) -> bool:
        return self._get_task_manager().release_input_wait(task_id)


class SidecarWatchCoordinator:
    """Unified directory watch coordinator backed by :class:`NativeWatchRegistry`."""

    def __init__(
        self,
        get_task_manager: Callable[[], TaskManager],
        event_bus: RuntimeEventBus | None = None,
        pending_dispatcher: PendingDispatcher | None = None,
    ) -> None:
        self._event_bus = event_bus
        self._pending_dispatcher = pending_dispatcher
        self._bridge = _WatchTaskBridge(get_task_manager, self)
        self.native_registry = NativeWatchRegistry(self._bridge)  # type: ignore[arg-type]
        self._lock = threading.RLock()
        self._entries_by_root: dict[Path, _WatchedEntry] = {}
        self._roots_by_kb: dict[str, Path] = {}

    def _publish_watch_event(self, entry: _WatchedEntry, status_str: str, message: str) -> None:
        if self._event_bus is None:
            return
        self._event_bus.publish(
            RuntimeEventType.WATCH_UPDATED,
            kb_id=entry.kb_dir.name or entry.kb,
            status=status_str,
            message=message,
            payload={
                "kb": entry.kb,
                "raw_dir": str(entry.raw_dir),
                "counters": dict(entry.counters),
            },
        )

    def _append_event(self, entry: _WatchedEntry, event: str, data: dict[str, Any]) -> None:
        with entry.lock:
            entry.append_locked(event, data)

    def _entry_for_root(self, root: Path) -> _WatchedEntry | None:
        with self._lock:
            return self._entries_by_root.get(root)

    def _is_current(self, entry: _WatchedEntry) -> bool:
        return self._entries_by_root.get(entry.kb_dir) is entry and not entry.stopping

    def _record_file_start(self, entry: _WatchedEntry, source_path: str) -> None:
        path = Path(source_path)
        with self._lock:
            if self._is_current(entry):
                data = {"path": str(path), "original_name": path.name}
                self._append_event(entry, "file_start", data)
                self._publish_watch_event(entry, "watching", f"Detected changed file: {path.name}")

    def _track_task(self, entry: _WatchedEntry, task_id: str, source_path: str) -> None:
        with self._lock:
            if self._is_current(entry):
                with entry.lock:
                    entry.tracked_tasks[task_id] = source_path

    def _sync_task_view(
        self,
        task_id: str,
        view: TaskView,
        *,
        entry: _WatchedEntry | None = None,
    ) -> None:
        if view.state not in TERMINAL:
            return
        if entry is None:
            entry = self._entry_for_root(Path(view.kb_dir).expanduser().resolve())
        if entry is None:
            return
        results = view.results
        unit = results[-1] if results else None
        status_str = (
            "added"
            if view.state == "completed" and (unit is None or unit.status == "completed")
            else (unit.status if unit is not None else view.state)
        )
        bucket = (
            "added"
            if status_str in {"added", "completed"}
            else "skipped"
            if status_str == "skipped"
            else "failed"
        )
        units = [asdict(item) for item in (unit.import_units if unit else ())]
        with self._lock:
            if not self._is_current(entry):
                return
            with entry.lock:
                source_path = entry.tracked_tasks.pop(task_id, None)
                if source_path is None:
                    return
                path = Path(source_path)
                entry.counters[bucket] += 1
                entry.append_locked(
                    "file_done",
                    {
                        "path": str(path),
                        "original_name": path.name,
                        "status": status_str,
                        "message": view.error or "",
                        "task_id": task_id,
                        "source_id": unit.source_id if unit else None,
                        "units": units,
                    },
                )
            self._publish_watch_event(entry, "watching", f"Processed {path.name} ({status_str})")

    def _sync_entry_tasks(self, entry: _WatchedEntry) -> None:
        with entry.lock:
            pending_ids = tuple(entry.tracked_tasks)
        for task_id in pending_ids:
            try:
                view = self._bridge.read_task(task_id)
            except KeyError:
                continue
            self._sync_task_view(task_id, view, entry=entry)

    def start(self, kb: str, kb_dir: Path, *, debounce: float = 2.0) -> _WatchedEntry:
        root = kb_dir.expanduser().resolve()
        raw_dir = root / "raw"
        if raw_dir.is_symlink():
            raise ValueError("Watch requires a local raw directory")
        raw_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            existing = self._entries_by_root.get(root)
            if existing is not None and not existing.watch.join(0):
                self._roots_by_kb[kb] = root
                return existing
            watch = self.native_registry.start(root, debounce=debounce)
            entry = _WatchedEntry(
                kb=kb,
                kb_dir=root,
                raw_dir=raw_dir,
                debounce=debounce,
                started_at=time.time(),
                watch=watch,
            )
            self._entries_by_root[root] = entry
            self._roots_by_kb[kb] = root
            self._publish_watch_event(entry, "watching", f"Started directory watch for {kb}")
        if self._pending_dispatcher is not None:
            self._pending_dispatcher.watch(root)
        return entry

    def get(self, kb: str) -> _WatchedEntry | None:
        with self._lock:
            root = self._roots_by_kb.get(kb)
            if root is None:
                return None
            entry = self._entries_by_root.get(root)
            if entry is None or entry.stopping or entry.watch.join(0):
                return None
            return entry

    def status(self, kb: str) -> dict[str, Any]:
        with self._lock:
            root = self._roots_by_kb.get(kb)
            entry = self._entries_by_root.get(root) if root is not None else None
        if entry is None:
            return {"kb": kb, "active": False}
        self._sync_entry_tasks(entry)
        active = not entry.stopping and not entry.watch.join(0)
        with entry.lock:
            counters = dict(entry.counters)
            recent = [
                {"ts": ev["ts"], "event": ev["event"], "data": ev.get("data", {})}
                for ev in entry.events
            ]
        return {
            "kb": entry.kb,
            "active": active,
            "started_at": entry.started_at,
            "raw_dir": str(entry.raw_dir),
            "debounce": entry.debounce,
            "counters": counters,
            "recent_events": recent,
        }

    def stop(self, kb: str) -> bool:
        with self._lock:
            root = self._roots_by_kb.get(kb)
            entry = self._entries_by_root.get(root) if root is not None else None
            if entry is None or entry.watch.join(0):
                return False
            entry.stopping = True
        entry.watch.stop()
        if not entry.watch.join(timeout=5.0):
            return True
        self._append_event(entry, "watcher_stopped", {"kb": kb})
        with self._lock:
            if root is not None and self._entries_by_root.get(root) is entry:
                del self._entries_by_root[root]
                self.native_registry.discard(entry.watch)
                for alias in [alias for alias, path in self._roots_by_kb.items() if path == root]:
                    del self._roots_by_kb[alias]
                self._publish_watch_event(entry, "stopped", f"Stopped directory watch for {kb}")
        return True

    def stop_all(self) -> None:
        self.native_registry.stop_all(close=True)
        for watch in self.native_registry.watches():
            watch.join(timeout=5.0)
        with self._lock:
            self._entries_by_root.clear()
            self._roots_by_kb.clear()


async def _stream_native_watch_events(
    coordinator: SidecarWatchCoordinator,
    kb: str,
    max_events: int | None,
    timeout_seconds: float | None,
    request: Request,
) -> AsyncIterator[str]:
    entry = await asyncio.to_thread(coordinator.get, kb)
    yield _sse("start", {"endpoint": "watch", "kb": kb, "active": entry is not None})
    if entry is None:
        yield _sse("error", {"message": f"No active watcher for KB: {kb}"})
        yield _sse("done", {})
        return
    if timeout_seconds is None:
        timeout_seconds = _WATCH_SSE_TIMEOUT
    next_seq = 0
    emitted = 0
    started = time.monotonic()
    try:
        while True:
            if await request.is_disconnected():
                return
            await asyncio.to_thread(coordinator._sync_entry_tasks, entry)
            with entry.lock:
                snapshot = list(entry.events)
            for ev in snapshot:
                if ev["seq"] < next_seq:
                    continue
                next_seq = ev["seq"] + 1
                yield _sse(ev["event"], ev["data"])
                emitted += 1
                if ev["event"] == "watcher_stopped":
                    yield _sse("done", {})
                    return
                if max_events is not None and emitted >= max_events:
                    yield _sse("done", {})
                    return
            if timeout_seconds is not None and (time.monotonic() - started) >= timeout_seconds:
                yield _sse("done", {})
                return
            await asyncio.sleep(0.1)
    except Exception as exc:
        yield _sse("error", {"message": f"Watch events stream failed: {exc}"})
    yield _sse("done", {})


def build_watch_router(coordinator: SidecarWatchCoordinator) -> APIRouter:
    """Create the watch router bound to a :class:`SidecarWatchCoordinator`."""
    router = APIRouter()

    @router.post("/api/v1/watch/start", response_model=WatchStatusResponse)
    async def watch_start_endpoint(
        request: WatchStartRequest,
        _: None = Depends(require_bearer_token),
    ) -> WatchStatusResponse:
        kb_dir = await asyncio.to_thread(resolve_kb, request.kb)
        try:
            await asyncio.to_thread(
                coordinator.start, request.kb, kb_dir, debounce=request.debounce
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Watch start failed: {exc}",
            ) from exc
        return WatchStatusResponse(**(await asyncio.to_thread(coordinator.status, request.kb)))

    @router.post("/api/v1/watch/stop", response_model=WatchStatusResponse)
    async def watch_stop_endpoint(
        request: KbRequest,
        _: None = Depends(require_bearer_token),
    ) -> WatchStatusResponse:
        await asyncio.to_thread(resolve_kb, request.kb)
        if not (await asyncio.to_thread(coordinator.stop, request.kb)):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No active watcher for KB: {request.kb}",
            )
        return WatchStatusResponse(**(await asyncio.to_thread(coordinator.status, request.kb)))

    @router.post("/api/v1/watch/status", response_model=WatchStatusResponse)
    async def watch_status_endpoint(
        request: KbRequest,
        _: None = Depends(require_bearer_token),
    ) -> WatchStatusResponse:
        await asyncio.to_thread(resolve_kb, request.kb)
        return WatchStatusResponse(**(await asyncio.to_thread(coordinator.status, request.kb)))

    @router.get("/api/v1/watch/events")
    async def watch_events_endpoint(
        request: Request,
        kb: str = Query(..., min_length=1),
        max_events: int | None = Query(default=None, ge=1),
        timeout_seconds: float | None = Query(default=None, ge=0),
        _: None = Depends(require_bearer_token),
    ) -> Any:
        await asyncio.to_thread(resolve_kb, kb)
        return StreamingResponse(
            _stream_native_watch_events(coordinator, kb, max_events, timeout_seconds, request),
            media_type="text/event-stream",
        )

    return router


__all__ = ["SidecarWatchCoordinator", "build_watch_router"]
