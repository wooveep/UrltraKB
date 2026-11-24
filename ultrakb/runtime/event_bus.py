"""Thread-safe runtime event bus with monotonic sequence numbers and SSE replay.

Emits Stage 0 frozen :class:`~ultrakb.runtime.events.RuntimeEvent` envelopes
(``ultrakb.runtime.event.v1``). Publishers may call from any worker/scheduler
thread while FastAPI SSE endpoints subscribe asynchronously with
``Last-Event-ID`` replay.
"""

from __future__ import annotations

import asyncio
import threading
from collections import deque
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any

from ultrakb.runtime.events import (
    EventDiagnostic,
    EventProgress,
    EventUsage,
    LogLevel,
    RuntimeEvent,
    RuntimeEventType,
)
from ultrakb.validation_policy import DiagnosticItem, PipelineStage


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


__all__ = [
    "RuntimeEventBus",
    "get_runtime_event_bus",
]
