"""Thread-safe runtime event bus with monotonic sequence numbers and SSE replay.

Emits Stage 0 frozen :class:`~ultrakb.runtime.events.RuntimeEvent` envelopes
(``ultrakb.runtime.event.v1``). Publishers may call from any worker/scheduler
thread while FastAPI SSE endpoints subscribe asynchronously with
``Last-Event-ID`` replay.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ultrakb.runtime.events import (
    EventDiagnostic,
    EventProgress,
    EventUsage,
    LogLevel,
    RuntimeEvent,
    RuntimeEventType,
)
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationSeverity,
)


@dataclass(frozen=True)
class _Subscriber:
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[RuntimeEvent]
    kb_id: str | None = None
    task_id: str | None = None

    def matches(self, event: RuntimeEvent) -> bool:
        if self.kb_id is not None and event.kb_id != self.kb_id:
            return False
        if self.task_id is not None and event.task_id != self.task_id:
            return False
        return True


def _parse_last_event_id(last_event_id: int | str | None) -> int:
    if last_event_id is None:
        return 0
    if isinstance(last_event_id, int) and not isinstance(last_event_id, bool):
        return max(0, last_event_id)
    if isinstance(last_event_id, str):
        cleaned = last_event_id.strip()
        if cleaned.isdigit():
            return int(cleaned)
    return 0


class RuntimeEventBus:
    """In-memory thread-safe ring buffer + fan-out pub/sub for ``RuntimeEvent``."""

    def __init__(self, *, capacity: int = 2048, subscriber_queue_size: int = 512) -> None:
        if capacity < 1:
            raise ValueError("capacity must be at least 1")
        if subscriber_queue_size < 1:
            raise ValueError("subscriber_queue_size must be at least 1")
        self._capacity = capacity
        self._subscriber_queue_size = subscriber_queue_size
        self._lock = threading.RLock()
        self._seq = 0
        self._buffer: deque[RuntimeEvent] = deque(maxlen=capacity)
        self._subscribers: set[_Subscriber] = set()

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def latest_seq(self) -> int:
        with self._lock:
            return self._seq

    def publish(
        self,
        event_type: RuntimeEventType | str,
        *,
        kb_id: str | None = None,
        task_id: str | None = None,
        source_id: str | None = None,
        session_id: str | None = None,
        stage: PipelineStage | str | None = None,
        status: str | None = None,
        message: str | None = None,
        level: LogLevel | None = None,
        progress: EventProgress | dict[str, Any] | None = None,
        diagnostic: EventDiagnostic | DiagnosticItem | dict[str, Any] | None = None,
        usage: EventUsage | dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> RuntimeEvent:
        """Assign the next monotonic ``seq``, buffer the event, and fan out."""
        resolved_type = (
            event_type if isinstance(event_type, RuntimeEventType) else RuntimeEventType(event_type)
        )
        resolved_stage: PipelineStage | None = None
        if stage is not None:
            resolved_stage = stage if isinstance(stage, PipelineStage) else PipelineStage(stage)
        resolved_progress: EventProgress | None = None
        if progress is not None:
            resolved_progress = (
                progress
                if isinstance(progress, EventProgress)
                else EventProgress.model_validate(progress)
            )
        resolved_diag: EventDiagnostic | None = None
        if diagnostic is not None:
            if isinstance(diagnostic, DiagnosticItem):
                resolved_diag = EventDiagnostic.from_diagnostic_item(diagnostic)
            elif isinstance(diagnostic, EventDiagnostic):
                resolved_diag = diagnostic
            else:
                resolved_diag = EventDiagnostic.model_validate(diagnostic)
        resolved_usage: EventUsage | None = None
        if usage is not None:
            resolved_usage = (
                usage if isinstance(usage, EventUsage) else EventUsage.model_validate(usage)
            )

        with self._lock:
            self._seq += 1
            event = RuntimeEvent(
                seq=self._seq,
                type=resolved_type,
                kb_id=kb_id,
                task_id=task_id,
                source_id=source_id,
                session_id=session_id,
                stage=resolved_stage,
                status=status,
                message=message,
                level=level,
                progress=resolved_progress,
                diagnostic=resolved_diag,
                usage=resolved_usage,
                payload=payload,
            )
            self._buffer.append(event)
            subscribers = tuple(self._subscribers)

        for subscriber in subscribers:
            if not subscriber.matches(event):
                continue
            self._deliver(subscriber, event)
        return event

    def publish_diagnostic(
        self,
        item: DiagnosticItem,
        *,
        kb_id: str | None = None,
        task_id: str | None = None,
        source_id: str | None = None,
    ) -> RuntimeEvent:
        """Convenience wrapper to emit a ``unit.diagnostic`` event."""
        return self.publish(
            RuntimeEventType.UNIT_DIAGNOSTIC,
            kb_id=kb_id,
            task_id=task_id,
            source_id=source_id,
            stage=PipelineStage(item.stage),
            message=item.message,
            diagnostic=item,
        )

    def history(
        self,
        *,
        since_seq: int = 0,
        kb_id: str | None = None,
        task_id: str | None = None,
    ) -> list[RuntimeEvent]:
        """Return buffered events strictly newer than ``since_seq``."""
        with self._lock:
            events = [ev for ev in self._buffer if ev.seq > since_seq]
        if kb_id is not None:
            events = [ev for ev in events if ev.kb_id == kb_id]
        if task_id is not None:
            events = [ev for ev in events if ev.task_id == task_id]
        return events

    @staticmethod
    def _deliver(subscriber: _Subscriber, event: RuntimeEvent) -> None:
        if subscriber.loop.is_closed():
            return

        def _enqueue() -> None:
            if subscriber.queue.full():
                try:
                    subscriber.queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                subscriber.queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

        try:
            subscriber.loop.call_soon_threadsafe(_enqueue)
        except RuntimeError:
            # Event loop closed concurrently during shutdown.
            pass

    async def subscribe(
        self,
        last_event_id: int | str | None = None,
        *,
        kb_id: str | None = None,
        task_id: str | None = None,
        heartbeat_seconds: float | None = 15.0,
    ) -> AsyncGenerator[RuntimeEvent | None, None]:
        """Yield missed buffered events after ``last_event_id``, then live events.

        When ``heartbeat_seconds`` is positive and no event arrives before the
        interval elapses, yields ``None`` so SSE callers can flush a keep-alive
        frame or check client disconnection.
        """
        since = _parse_last_event_id(last_event_id)
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[RuntimeEvent] = asyncio.Queue(maxsize=self._subscriber_queue_size)
        subscriber = _Subscriber(loop=loop, queue=queue, kb_id=kb_id, task_id=task_id)

        with self._lock:
            backlog = [ev for ev in self._buffer if ev.seq > since and subscriber.matches(ev)]
            self._subscribers.add(subscriber)

        last_yielded = since
        try:
            for event in backlog:
                last_yielded = event.seq
                yield event
            while True:
                if heartbeat_seconds is not None and heartbeat_seconds > 0:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
                    except asyncio.TimeoutError:
                        yield None
                        continue
                else:
                    event = await queue.get()
                if event.seq <= last_yielded:
                    continue
                last_yielded = event.seq
                yield event
        finally:
            with self._lock:
                self._subscribers.discard(subscriber)


_DEFAULT_BUS_LOCK = threading.Lock()
_DEFAULT_BUS: RuntimeEventBus | None = None


def get_runtime_event_bus() -> RuntimeEventBus:
    """Return the process-wide default :class:`RuntimeEventBus`."""
    global _DEFAULT_BUS
    with _DEFAULT_BUS_LOCK:
        if _DEFAULT_BUS is None:
            _DEFAULT_BUS = RuntimeEventBus()
        return _DEFAULT_BUS


def extract_usage_counts(raw: dict[str, Any]) -> dict[str, int] | None:
    """Extract non-negative ``prompt_tokens``, ``completion_tokens``, and ``calls``."""
    prompt = raw.get("prompt_tokens")
    if prompt is None:
        prompt = raw.get("input_tokens", raw.get("input_total"))
    if prompt is None and ("input_cached" in raw or "input_uncached" in raw):
        cached = raw.get("input_cached") or 0
        uncached = raw.get("input_uncached") or 0
        if (
            isinstance(cached, int)
            and not isinstance(cached, bool)
            and cached >= 0
            and isinstance(uncached, int)
            and not isinstance(uncached, bool)
            and uncached >= 0
        ):
            prompt = cached + uncached
    completion = raw.get("completion_tokens")
    if completion is None:
        completion = raw.get("output_tokens", raw.get("output_total", raw.get("output")))
    calls = raw.get("calls")
    if calls is None:
        calls = raw.get("requests", raw.get("actual_sends"))
    out: dict[str, int] = {}
    if isinstance(prompt, int) and not isinstance(prompt, bool) and prompt >= 0:
        out["prompt_tokens"] = prompt
    if isinstance(completion, int) and not isinstance(completion, bool) and completion >= 0:
        out["completion_tokens"] = completion
    if isinstance(calls, int) and not isinstance(calls, bool) and calls >= 0:
        out["calls"] = calls
    return out or None


class WorkerEventTracker:
    """Track live stage, token usage, completed pages, and emitted diagnostics in a worker."""

    def __init__(self, emit: Callable[[dict[str, Any]], None]) -> None:
        self._emit = emit
        self._lock = threading.Lock()
        self.current_stage: str | None = None
        self.live_usage: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}
        self._compile_completed: dict[str, int] = {}
        self.pages_completed: int = 0
        self._emitted_diagnostic_ids: set[str] = set()

    def observe(self, value: dict[str, Any]) -> dict[str, Any] | None:
        """Update live telemetry from ``value`` and return an optional derived event."""
        kind = value.get("event")
        with self._lock:
            if isinstance(value.get("stage"), str):
                self.current_stage = value["stage"]
            elif kind == "activity" and isinstance(value.get("data"), dict):
                act_stage = value["data"].get("stage")
                if isinstance(act_stage, str):
                    self.current_stage = act_stage
            if kind in {"usage", "model_usage", "model_usage_progress"} and isinstance(
                value.get("data"), dict
            ):
                extracted = extract_usage_counts(value["data"])
                if extracted:
                    for key, count in extracted.items():
                        self.live_usage[key] = max(self.live_usage[key], count)
            if kind == "compile_work" and isinstance(value.get("data"), dict):
                work = value["data"]
                work_stage = str(work.get("stage") or PipelineStage.COMPILING_PAGES.value)
                completed = work.get("completed")
                pending = work.get("pending", 0)
                if isinstance(completed, int) and completed > self._compile_completed.get(
                    work_stage, 0
                ):
                    self._compile_completed[work_stage] = completed
                    total = (
                        completed + pending if isinstance(pending, int) and pending >= 0 else None
                    )
                    return self._build_page_completed(
                        stage=work_stage, completed=completed, total=total
                    )
        return None

    def _build_page_completed(
        self,
        *,
        page_path: str | None = None,
        stage: str = PipelineStage.COMPILING_PAGES.value,
        completed: int | None = None,
        total: int | None = None,
        source_id: str | None = None,
    ) -> dict[str, Any]:
        self.pages_completed += 1
        current = completed if completed is not None else self.pages_completed
        detail: dict[str, Any] = {"completed": current}
        if page_path is not None:
            detail["page_path"] = page_path
        if total is not None:
            detail["total"] = total
        progress: dict[str, Any] = {"current": current, "unit": "pages"}
        if total is not None and total >= current:
            progress["total"] = total
            if total > 0:
                progress["percent"] = round((current / total) * 100.0, 2)
        return {
            "event": "page_completed",
            "stage": stage,
            "source_id": source_id,
            "message": f"Completed page {page_path}" if page_path else None,
            "progress": progress,
            "data": detail,
        }

    def usage_snapshot(self, *, executor: Any = None) -> dict[str, int]:
        with self._lock:
            snap = dict(self.live_usage)
        exec_calls = getattr(executor, "calls", 0) if executor is not None else 0
        if isinstance(exec_calls, int) and not isinstance(exec_calls, bool):
            snap["calls"] = max(snap["calls"], exec_calls)
        return snap

    def emit_diagnostic(self, item: DiagnosticItem, *, source_id: str | None = None) -> None:
        self._emit(
            {
                "event": "diagnostic",
                "source_id": source_id,
                "stage": item.stage,
                "data": item.to_dict(),
            }
        )

    def emit_page_completed(
        self,
        *,
        page_path: str | None = None,
        stage: str = PipelineStage.COMPILING_PAGES.value,
        completed: int | None = None,
        total: int | None = None,
        source_id: str | None = None,
    ) -> None:
        with self._lock:
            payload = self._build_page_completed(
                page_path=page_path,
                stage=stage,
                completed=completed,
                total=total,
                source_id=source_id,
            )
        self._emit(payload)

    def emit_heartbeat(self, elapsed_seconds: float, *, executor: Any = None) -> None:
        self._emit(
            {
                "event": "heartbeat",
                "stage": self.current_stage,
                "usage": self.usage_snapshot(executor=executor),
                "data": {
                    "elapsed_seconds": round(elapsed_seconds, 3),
                    "stage": self.current_stage,
                },
            }
        )

    def flush_stored_diagnostics(
        self,
        kb_dir: Path,
        *,
        execution_id: str | None = None,
        source_id: str | None = None,
    ) -> None:
        if execution_id is None and source_id is None:
            return
        from ultrakb.application.diagnostics import list_stored_diagnostics

        records = list_stored_diagnostics(kb_dir, source_id=source_id, execution_id=execution_id)
        for record in reversed(records):
            with self._lock:
                if record.diagnostic_id in self._emitted_diagnostic_ids:
                    continue
                self._emitted_diagnostic_ids.add(record.diagnostic_id)
            self.emit_diagnostic(record.item, source_id=record.source_id)


class WorkerHeartbeatEmitter:
    """Periodic worker heartbeat and live diagnostic flusher bound to one unit."""

    def __init__(
        self,
        tracker: WorkerEventTracker,
        context: Any,
        kb_dir: Path,
        *,
        stopped: threading.Event,
        interval: float = 15.0,
    ) -> None:
        self._tracker = tracker
        self._context = context
        self._kb_dir = kb_dir
        self._stopped = stopped
        self._interval = interval
        self._started = time.monotonic()
        self._done = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._interval <= 0:
            return
        self._thread = threading.Thread(
            target=self._run, name="ultrakb-worker-heartbeat", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._done.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)

    def _run(self) -> None:
        while not self._done.wait(self._interval):
            if self._stopped.is_set():
                return
            execution = getattr(self._context, "storage_execution", None)
            exec_id = getattr(execution, "execution_id", None)
            if exec_id:
                self._tracker.flush_stored_diagnostics(self._kb_dir, execution_id=exec_id)
            self._tracker.emit_heartbeat(
                time.monotonic() - self._started,
                executor=getattr(self._context, "executor", None),
            )


def finalize_unit_telemetry(
    tracker: WorkerEventTracker,
    request: Any,
    result: Any,
    context: Any,
    kb_dir: Path,
) -> None:
    """Flush any remaining stored diagnostics and emit page completion summaries."""
    execution = getattr(context, "storage_execution", None)
    exec_id = getattr(execution, "execution_id", None)
    if exec_id:
        tracker.flush_stored_diagnostics(kb_dir, execution_id=exec_id)
    if result is None:
        return
    req_name = type(request).__name__
    if req_name == "SavePage" and getattr(result, "status", None) == "completed":
        tracker.emit_page_completed(
            page_path=getattr(request, "path", None),
            stage=PipelineStage.PUBLISHING.value,
            completed=1,
            total=1,
        )
        return
    resources: tuple[Any, ...] = getattr(result, "resources", ())
    if tracker.pages_completed == 0 and resources:
        wiki_pages = [str(r) for r in resources if str(r).endswith(".md")]
        total = len(wiki_pages)
        for idx, page in enumerate(wiki_pages, start=1):
            tracker.emit_page_completed(
                page_path=page,
                stage=PipelineStage.COMPILING_PAGES.value,
                completed=idx,
                total=total,
            )


def emit_error_diagnostic(
    tracker: WorkerEventTracker,
    *,
    code: str,
    message: str,
    severity: ValidationSeverity = ValidationSeverity.HARD_ERROR,
    stage: PipelineStage = PipelineStage.COMPILING_PAGES,
    recoverable: bool = False,
    suggested_action: SuggestedAction = SuggestedAction.NONE,
) -> None:
    """Emit a structured ``unit.diagnostic`` event from a worker failure path."""
    tracker.emit_diagnostic(
        DiagnosticItem(
            code=code,
            severity=severity,
            stage=stage.value,
            message=message,
            recoverable=recoverable,
            suggested_action=suggested_action.value,
        )
    )


def classify_worker_exception(exc: Exception, tracker: WorkerEventTracker) -> Any:
    """Map a worker exception to a durable :class:`UnitResult` and emit diagnostic telemetry."""
    from ultrakb.application.model_connections import ConnectionRequired
    from ultrakb.inputs import InputChanged
    from ultrakb.lifecycle import KnowledgeBaseIncomplete, KnowledgeBaseRemoved
    from ultrakb.llm_execution import ModelBudgetExceeded, ModelDeadlineExceeded
    from ultrakb.locks import LockCancelled
    from ultrakb.mutation import RecoveryRequired
    from ultrakb.runtime.records import UnitResult
    from ultrakb.storage.database import StorageFormatError

    if isinstance(exc, InputChanged):
        emit_error_diagnostic(
            tracker,
            code="input_changed",
            message="Input changed during preparation",
            stage=PipelineStage.ACQUIRING,
            recoverable=True,
            suggested_action=SuggestedAction.RETRY_ITEM,
        )
        return UnitResult("failed", error="Input changed during preparation")
    if isinstance(exc, (ModelBudgetExceeded, ModelDeadlineExceeded)):
        msg = f"Task stopped ({type(exc).__name__})"
        emit_error_diagnostic(
            tracker,
            code=type(exc).__name__.lower(),
            message=msg,
            severity=ValidationSeverity.SOFT_WARNING,
            recoverable=True,
            suggested_action=SuggestedAction.CONFIGURE_CAPACITY,
        )
        return UnitResult("stopped", error=msg, halt=True)
    if isinstance(exc, LockCancelled):
        return UnitResult("stopped")
    if isinstance(exc, (KnowledgeBaseRemoved, KnowledgeBaseIncomplete, StorageFormatError)):
        return UnitResult(
            "blocked", error="Knowledge base is unavailable; reopen or diagnose it", halt=True
        )
    if isinstance(exc, RecoveryRequired):
        emit_error_diagnostic(
            tracker, code="recovery_required", message="Knowledge base needs repair"
        )
        return UnitResult("blocked", error="Knowledge base needs repair", halt=True)
    if isinstance(exc, ConnectionRequired):
        emit_error_diagnostic(tracker, code="connection_required", message=str(exc))
        return UnitResult("blocked", error=str(exc), halt=True, unfinished=("connection_setup",))
    return UnitResult("failed", error=f"Operation failed ({type(exc).__name__})")


__all__ = [
    "RuntimeEventBus",
    "WorkerEventTracker",
    "WorkerHeartbeatEmitter",
    "classify_worker_exception",
    "emit_error_diagnostic",
    "extract_usage_counts",
    "finalize_unit_telemetry",
    "get_runtime_event_bus",
]
