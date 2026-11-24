"""Watch lifecycle and watch SSE endpoints unified onto :class:`NativeWatchRegistry`."""

from __future__ import annotations

import asyncio
import os
import threading
import time
import uuid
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
from ultrakb.runtime.records import TERMINAL, TaskView, UnitResult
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
    reaped_tasks: set[str] = field(default_factory=set)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


class _WatchTaskBridge:
    """TaskManager facade bound to :class:`NativeWatchRegistry` for watch telemetry."""

    def __init__(
        self,
        get_task_manager: Callable[[], TaskManager],
        coordinator: SidecarWatchCoordinator,
    ) -> None:
        self._get_task_manager = get_task_manager
        self._coordinator = coordinator
        self._synthetic: dict[str, TaskView] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _legacy_add_override() -> Callable[..., Any] | None:
        from ultrakb import watch_service
        from ultrakb.application.documents import _add_for_api

        current = getattr(watch_service, "_add_for_api", None)
        if current is not None and current is not _add_for_api:
            return current
        return None

    def submit(self, kb_dir: Path, requests: Sequence[UnitRequest], **kwargs: Any) -> str:
        root = kb_dir.expanduser().resolve()
        source_path = (
            requests[0].source if requests and isinstance(requests[0], ImportFile) else str(root)
        )
        self._coordinator._record_file_start(root, source_path)

        override = self._legacy_add_override()
        if override is not None and requests and isinstance(requests[0], ImportFile):
            task_id = uuid.uuid4().hex
            path = Path(requests[0].source)
            try:
                result = override(path, root, bundle=None)
                status_str = str(getattr(result, "status", "added"))
                message = str(getattr(result, "message", ""))
                unit_status = "completed" if status_str == "added" else status_str
                if unit_status not in {
                    "completed",
                    "skipped",
                    "failed",
                    "stopped",
                    "blocked",
                    "partial",
                }:
                    unit_status = "completed"
                view = TaskView(
                    task_id,
                    str(root),
                    "ImportFile",
                    "completed" if unit_status in {"completed", "skipped"} else "failed",
                    "completed" if unit_status in {"completed", "skipped"} else "failed",
                    1,
                    (UnitResult(unit_status, resources=(str(path),)),),
                    False,
                    True,
                    current_source=str(path),
                )
                self._coordinator._record_file_done(
                    root,
                    str(path),
                    status_str=status_str,
                    message=message,
                    extra={
                        "source_id": getattr(result, "source_id", None),
                        "source_revision_id": getattr(result, "source_revision_id", None),
                    },
                )
            except Exception as exc:
                view = TaskView(
                    task_id,
                    str(root),
                    "ImportFile",
                    "failed",
                    "failed",
                    1,
                    (UnitResult("failed", error=str(exc)),),
                    False,
                    True,
                    error=str(exc),
                    current_source=str(path),
                )
                self._coordinator._record_file_done(
                    root,
                    str(path),
                    status_str="failed",
                    message=f"Failed to add: {path.name}: {exc}",
                )
            with self._lock:
                self._synthetic[task_id] = view
            return task_id

        manager = self._get_task_manager()
        task_id = manager.submit(root, requests, **kwargs)
        self._coordinator._track_task(root, task_id, source_path)
        return task_id

    def get(self, task_id: str) -> TaskView:
        with self._lock:
            synthetic = self._synthetic.get(task_id)
        if synthetic is not None:
            return synthetic
        view = self._get_task_manager().get(task_id)
        self._coordinator._sync_task_view(task_id, view)
        return view

    def release_input_wait(self, task_id: str) -> bool:
        with self._lock:
            if task_id in self._synthetic:
                return False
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
            entry.seq += 1
            entry.events.append({"seq": entry.seq, "ts": time.time(), "event": event, "data": data})

    def _record_file_start(self, root: Path, source_path: str) -> None:
        with self._lock:
            entry = self._entries_by_root.get(root)
        if entry is None:
            return
        path = Path(source_path)
        self._append_event(entry, "file_start", {"path": str(path), "original_name": path.name})
        self._publish_watch_event(entry, "watching", f"Detected changed file: {path.name}")

    def _record_file_done(
        self,
        root: Path,
        source_path: str,
        *,
        status_str: str,
        message: str = "",
        extra: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            entry = self._entries_by_root.get(root)
        if entry is None:
            return
        path = Path(source_path)
        bucket = (
            "added"
            if status_str in {"added", "completed"}
            else ("skipped" if status_str == "skipped" else "failed")
        )
        with entry.lock:
            entry.counters[bucket] = entry.counters.get(bucket, 0) + 1
        payload: dict[str, Any] = {
            "path": str(path),
            "original_name": path.name,
            "status": status_str,
            "message": message,
        }
        if extra:
            payload.update(extra)
        self._append_event(entry, "file_done", payload)
        self._publish_watch_event(entry, "watching", f"Processed {path.name} ({status_str})")

    def _track_task(self, root: Path, task_id: str, source_path: str) -> None:
        with self._lock:
            entry = self._entries_by_root.get(root)
        if entry is None:
            return
        with entry.lock:
            entry.tracked_tasks[task_id] = source_path

    def _sync_task_view(self, task_id: str, view: TaskView) -> None:
        if view.state not in TERMINAL:
            return
        root = Path(view.kb_dir).expanduser().resolve()
        with self._lock:
            entry = self._entries_by_root.get(root)
        if entry is None:
            return
        with entry.lock:
            if task_id in entry.reaped_tasks or task_id not in entry.tracked_tasks:
                return
            source_path = entry.tracked_tasks[task_id]
            entry.reaped_tasks.add(task_id)
        unit = view.results[-1] if view.results else None
        status_str = (
            "added"
            if view.state == "completed" and (unit is None or unit.status == "completed")
            else (unit.status if unit is not None else view.state)
        )
        self._record_file_done(
            root,
            source_path,
            status_str=status_str,
            message=view.error or "",
            extra={
                "task_id": task_id,
                "units": [asdict(u) for u in (unit.import_units if unit else ())],
            },
        )

    def _sync_entry_tasks(self, entry: _WatchedEntry) -> None:
        with entry.lock:
            pending_ids = [tid for tid in entry.tracked_tasks if tid not in entry.reaped_tasks]
        for task_id in pending_ids:
            try:
                view = self._bridge.get(task_id)
            except KeyError:
                continue
            self._sync_task_view(task_id, view)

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
            if debounce == 2.0:
                watch = self.native_registry.start(root)
            else:
                if not self.native_registry._accepting:
                    raise RuntimeError("Application is no longer accepting subscriptions")
                watch = NativeWatch(
                    root,
                    self.native_registry.manager,
                    debounce=debounce,
                    scan_interval=min(1.0, debounce),
                )
                self.native_registry._watches[root] = watch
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
        if self._pending_dispatcher is not None:
            self._pending_dispatcher.watch(root)
        self._publish_watch_event(entry, "watching", f"Started directory watch for {kb}")
        return entry

    def get(self, kb: str) -> _WatchedEntry | None:
        with self._lock:
            root = self._roots_by_kb.get(kb)
            if root is None:
                return None
            entry = self._entries_by_root.get(root)
            if entry is None or entry.watch.join(0):
                return None
            return entry

    def status(self, kb: str) -> dict[str, Any]:
        with self._lock:
            root = self._roots_by_kb.get(kb)
            entry = self._entries_by_root.get(root) if root is not None else None
        if entry is None:
            return {"kb": kb, "active": False}
        self._sync_entry_tasks(entry)
        active = not entry.watch.join(0)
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
        entry.watch.stop()
        entry.watch.join(timeout=5.0)
        self._append_event(entry, "watcher_stopped", {"kb": kb})
        self._publish_watch_event(entry, "stopped", f"Stopped directory watch for {kb}")
        with self._lock:
            if root is not None and self._entries_by_root.get(root) is entry:
                self._entries_by_root.pop(root, None)
                self.native_registry._watches.pop(root, None)
            if self._roots_by_kb.get(kb) == root:
                self._roots_by_kb.pop(kb, None)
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
