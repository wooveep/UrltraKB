"""Worker scheduling, IPC polling, receipt reconciliation, and EventBus hooks.

Extracted from :mod:`ultrakb.runtime.tasks` so ``tasks.py`` stays compact and
readable while preserving the exact spawn-worker protocol and durability rules.
"""

from __future__ import annotations

import json
import logging
import queue
import time
from collections import deque
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ultrakb.config_state import ConfigSnapshot
from ultrakb.locks import atomic_write_json
from ultrakb.runtime.events import EventProgress, EventUsage, RuntimeEventType
from ultrakb.runtime.recognition_batch import prepare_batch
from ultrakb.runtime.records import (
    TERMINAL,
    TaskView,
    UnitIdentity,
    UnitResult,
    read_receipt,
)
from ultrakb.runtime.requests import RecompileDocument, RunPendingJob, UnitRequest
from ultrakb.validation_policy import PipelineStage

if TYPE_CHECKING:
    from ultrakb.runtime.event_bus import RuntimeEventBus
    from ultrakb.runtime.tasks import TaskManager

logger = logging.getLogger(__name__)

_STAGE_MAP: dict[str, PipelineStage] = {
    "preparing": PipelineStage.ACQUIRING,
    "acquiring": PipelineStage.ACQUIRING,
    "converting": PipelineStage.PARSING,
    "parsing": PipelineStage.PARSING,
    "indexing": PipelineStage.INDEXING,
    "compiling": PipelineStage.COMPILING_PAGES,
    "compiling_summary": PipelineStage.COMPILING_SUMMARY,
    "compiling_pages": PipelineStage.COMPILING_PAGES,
    "committed": PipelineStage.PUBLISHING,
    "publishing": PipelineStage.PUBLISHING,
}


@dataclass
class _Task:
    view: TaskView
    requests: tuple[UnitRequest, ...] = field(default=(), repr=False)
    identities: tuple[UnitIdentity, ...] = ()
    snapshot: ConfigSnapshot | None = field(default=None, repr=False)
    ready_at: float = 0.0
    wait_delay: float = 0.25
    require_verified_connection: bool = False
    config_location: tuple[Path, Path] | None = None
    recognition_batch: Any = field(default=None, repr=False)


@dataclass
class _Attempt:
    process: Any
    control: Any
    events: Any
    identity: UnitIdentity
    result: UnitResult | None = None
    deferred: bool = False
    deferred_reason: str = "lease"
    unconfirmed: bool = False
    stop_sent: bool = False
    eof: bool = False
    last_sequence: int = 0
    terminal_sequence: int | None = None


def _kb_id_for_view(view: TaskView) -> str:
    return Path(view.kb_dir).name or view.kb_dir


def _usage_from_dict(raw: dict[str, Any] | None) -> EventUsage | None:
    if not isinstance(raw, dict):
        return None
    prompt = raw.get("prompt_tokens") or raw.get("input_tokens") or 0
    completion = raw.get("completion_tokens") or raw.get("output_tokens") or 0
    calls = raw.get("calls") or raw.get("requests") or 0
    if not all(
        isinstance(v, int) and not isinstance(v, bool) and v >= 0
        for v in (prompt, completion, calls)
    ):
        return None
    return EventUsage(prompt_tokens=prompt, completion_tokens=completion, calls=calls)


def emit_task_updated(event_bus: RuntimeEventBus | None, view: TaskView) -> None:
    """Publish a ``task.updated`` event on ``event_bus`` if configured."""
    if event_bus is None:
        return
    completed = len(view.results)
    percent = round((completed / view.total) * 100.0, 2) if view.total > 0 else None
    try:
        event_bus.publish(
            RuntimeEventType.TASK_UPDATED,
            kb_id=_kb_id_for_view(view),
            task_id=view.id,
            status=view.state,
            stage=_STAGE_MAP.get(view.stage),
            message=view.error,
            progress=EventProgress(
                current=min(completed, view.total),
                total=view.total,
                unit="units",
                percent=percent,
            ),
            usage=_usage_from_dict(view.usage),
            payload={
                "operation": view.operation,
                "stage_raw": view.stage,
                "succeeded": view.succeeded,
                "skipped": view.skipped,
                "failed": view.failed,
                "unfinished": view.unfinished,
                "current_source": view.current_source,
            },
        )
    except Exception:
        logger.debug("Ignoring event bus publication error for task %s", view.id, exc_info=True)


def emit_unit_finished(
    event_bus: RuntimeEventBus | None,
    view: TaskView,
    result: UnitResult,
    *,
    source_id: str | None = None,
) -> None:
    """Publish a ``unit.finished`` event after a unit receipt is confirmed."""
    if event_bus is None:
        return
    try:
        event_bus.publish(
            RuntimeEventType.UNIT_FINISHED,
            kb_id=_kb_id_for_view(view),
            task_id=view.id,
            source_id=source_id,
            status=result.status,
            message=result.error,
            usage=_usage_from_dict(result.usage),
            payload={
                "resources": list(result.resources),
                "unfinished": list(result.unfinished),
                "quality": list(result.quality),
            },
        )
    except Exception:
        logger.debug("Ignoring unit.finished event publication error", exc_info=True)


def load_task_history(history_dir: Path, receipt_dir: Path) -> dict[str, _Task]:
    """Load persisted terminal/interrupted task summaries and recover confirmed receipts."""
    tasks: dict[str, _Task] = {}
    for path in history_dir.glob("*.json"):
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            view = TaskView.from_summary(saved["view"])
            identities = tuple(UnitIdentity(**item) for item in saved["identities"])
            results = list(view.results)
            for identity in identities[len(results) :]:
                result = read_receipt(receipt_dir, identity)
                if result is None:
                    break
                results.append(result)
            view = replace(view, results=tuple(results))
            from ultrakb.runtime.history import with_retained_usage

            view = with_retained_usage(view, results)
            if view.state == "interrupted" and len(results) == view.total:
                view = replace(
                    view,
                    stage="results-confirmed",
                    error="Business results confirmed; previous process cleanup is unverified",
                )
            tasks[view.id] = _Task(view, identities=identities)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return tasks


def persist_task(history_dir: Path, task: _Task) -> None:
    """Atomically write the task summary and unit identities."""
    atomic_write_json(
        history_dir / f"{task.view.id}.json",
        {"view": task.view.summary(), "identities": [asdict(i) for i in task.identities]},
    )


def start_attempt(manager: TaskManager, task: _Task) -> None:
    """Spawn a fresh worker process for the next uncompleted unit of ``task``."""
    import ultrakb.runtime.tasks as tasks_module

    if not prepare_batch(task, manager._update):
        return
    index = len(task.view.results)
    identity = task.identities[index]
    parent, child = manager._context.Pipe()
    events = manager._context.Queue(maxsize=128)
    prepared_dir = Path(manager._preparations.name) / identity.task_id / identity.unit_id
    process = manager._context.Process(
        target=tasks_module.run_unit,
        args=(
            task.requests[index],
            identity,
            task.snapshot,
            manager.receipt_dir,
            child,
            events,
            prepared_dir,
            task.view.retry_of,
            task.require_verified_connection,
            task.config_location,
            task.recognition_batch.owner if task.recognition_batch else None,
        ),
        name=f"ultrakb-unit-{identity.task_id[:8]}-{identity.unit_id}",
    )
    try:
        prepared_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        process.start()
    except Exception:
        parent.close()
        events.close()
        manager._update(task, state="failed", stage="failed", error="Worker could not start")
        manager._discard_inputs(task.view.id)
        return
    finally:
        child.close()
    manager._active[task.view.id] = _Attempt(process, parent, events, identity)
    request = task.requests[index]
    manager._update(
        task,
        state="running",
        stage="preparing",
        processes_reaped=False,
        current_source=manager._request_source(request),
    )


def send_stop(manager: TaskManager, task: _Task, attempt: _Attempt) -> None:
    if not attempt.stop_sent:
        try:
            attempt.control.send("stop")
        except (OSError, EOFError):
            pass
        attempt.stop_sent = True
        manager._update(task, state="stopping", stage="stopping")


def poll_control(manager: TaskManager, task: _Task, attempt: _Attempt) -> None:
    if task.view.stop_requested:
        send_stop(manager, task, attempt)
    if attempt.eof:
        return
    for _ in range(32):
        try:
            if not attempt.control.poll():
                break
            message = attempt.control.recv()
        except (OSError, EOFError):
            attempt.eof = True
            break
        if message.get("identity") != asdict(attempt.identity):
            continue
        kind = message.get("kind")
        if kind == "snapshot":
            snapshot = message["snapshot"]
            if not isinstance(snapshot, ConfigSnapshot) or snapshot.kb_dir != task.view.kb_dir:
                attempt.control.close()
                attempt.eof = True
                continue
            task.snapshot = snapshot
            manager._update(
                task, started_at=task.view.started_at or datetime.now(timezone.utc).isoformat()
            )
            try:
                attempt.control.send("snapshot-ack")
            except (OSError, EOFError):
                attempt.eof = True
        elif kind == "deferred":
            attempt.deferred = True
            attempt.deferred_reason = "input" if message.get("reason") == "input" else "lease"
        elif kind in ("result", "unconfirmed"):
            attempt.result = message["result"]
            attempt.terminal_sequence = message.get("sequence")
            attempt.unconfirmed = kind == "unconfirmed"
            if message.get("truncated"):
                manager._update(task, persist=False, text_truncated=True)


def _forward_progress_event(
    event_bus: RuntimeEventBus | None,
    view: TaskView,
    data: dict[str, Any],
) -> None:
    if event_bus is None:
        return
    kind = data.get("event")
    kb_id = _kb_id_for_view(view)
    try:
        if kind == "delta":
            text = data.get("data", {}).get("text")
            if isinstance(text, str):
                event_bus.publish(
                    RuntimeEventType.CHAT_DELTA,
                    kb_id=kb_id,
                    task_id=view.id,
                    message=text,
                )
        elif kind == "diagnostic" and isinstance(data.get("data"), dict):
            event_bus.publish(
                RuntimeEventType.UNIT_DIAGNOSTIC,
                kb_id=kb_id,
                task_id=view.id,
                source_id=data.get("source_id"),
                diagnostic=data["data"],
            )
        elif "stage" in data and data["stage"] in _STAGE_MAP:
            event_bus.publish(
                RuntimeEventType.UNIT_STAGE,
                kb_id=kb_id,
                task_id=view.id,
                stage=_STAGE_MAP[data["stage"]],
                payload={"source": data.get("source")},
            )
    except Exception:
        logger.debug("Ignoring progress event forwarding error", exc_info=True)


def drain_progress(manager: TaskManager, task: _Task, attempt: _Attempt) -> dict[str, Any] | None:
    latest_usage = None
    for _ in range(128):
        try:
            event = attempt.events.get_nowait()
        except (queue.Empty, OSError, EOFError, ValueError):
            break
        if event.get("identity") != asdict(attempt.identity):
            continue
        if event["sequence"] <= attempt.last_sequence:
            continue
        truncated = task.view.text_truncated or event["sequence"] != attempt.last_sequence + 1
        attempt.last_sequence = event["sequence"]
        data = event["data"]
        _forward_progress_event(manager.event_bus, task.view, data)
        if data.get("event") == "compile_work":
            manager._update(task, persist=False, compile_work=data["data"])
            continue
        if data.get("event") in {"model_usage", "model_usage_progress"}:
            latest_usage = data["data"]
            if truncated != task.view.text_truncated:
                manager._update(task, persist=False, text_truncated=truncated)
            continue
        stage = data.get("stage", task.view.stage)
        text = task.view.text
        usage = task.view.usage
        model_usage = task.view.model_usage
        activities = {item["activity_id"]: item for item in task.view.activities}
        completed = set(task.view.completed_stages)
        source_count, unit_count = task.view.source_count, task.view.unit_count
        if data.get("event") == "activity":
            detail = data["data"]
            if detail["status"] == "started":
                activities[detail["activity_id"]] = detail
            elif detail["activity_id"] in activities:
                activities.pop(detail["activity_id"])
                if detail["status"] == "completed":
                    completed.add(detail["stage"])
                source_count = max(source_count, detail.get("source_count", 0))
                unit_count = max(unit_count, detail.get("unit_count", 0))
        priority = {"answering": 1, "preparing": 2, "retrieving": 3, "reading": 4, "saving": 5}
        if activities:
            stage = max(activities.values(), key=lambda item: priority.get(item["stage"], 0))[
                "stage"
            ]
        if data.get("event") == "answer_start":
            text = ""
        if data.get("event") == "usage":
            from ultrakb.agent.token_usage import TokenUsage

            usage = TokenUsage.from_dict(data["data"]).to_dict()
        if data.get("event") == "delta":
            text += data["data"]["text"]
            if len(text) > 1_000_000:
                text, truncated = text[-1_000_000:], True
        manager._update(
            task,
            persist=False,
            stage=stage,
            current_source=data.get("source", task.view.current_source),
            text=text,
            text_truncated=truncated,
            usage=usage,
            model_usage=model_usage,
            activities=tuple(activities.values()),
            completed_stages=tuple(sorted(completed)),
            source_count=source_count,
            unit_count=unit_count,
        )
    return latest_usage


def finish_attempt(
    manager: TaskManager,
    task: _Task,
    attempt: _Attempt,
    *,
    model_usage: Any = None,
) -> None:
    attempt.process.join()
    exitcode = attempt.process.exitcode
    attempt.control.close()
    attempt.events.close()
    attempt.events.join_thread()
    attempt.process.close()
    del manager._active[task.view.id]
    manager._update(task, processes_reaped=True, activities=())
    if attempt.deferred and exitcode == 0:
        if task.view.stop_requested:
            manager._update(task, state="stopped", stage="stopped")
            manager._discard_inputs(task.view.id)
        else:
            task.ready_at = time.monotonic() + task.wait_delay
            task.wait_delay = min(2, task.wait_delay * 2)
            manager._update(
                task,
                state="waiting",
                stage="waiting-input" if attempt.deferred_reason == "input" else "waiting",
            )
            manager._pending.append(task.view.id)
        return
    manager._discard_inputs(task.view.id, attempt.identity.unit_id)
    receipt = read_receipt(manager.receipt_dir, attempt.identity)
    if receipt is None or attempt.unconfirmed:
        manager._update(
            task,
            state="interrupted",
            stage="unconfirmed",
            error="Worker result could not be confirmed; remaining units were not started",
            text=attempt.result.output if attempt.result else task.view.text,
            model_usage=model_usage or task.view.model_usage,
        )
        return
    result = receipt
    if attempt.result is not None and attempt.result.summary() == receipt.summary():
        result = attempt.result
    current = task.requests[len(task.view.results)]
    if isinstance(current, RecompileDocument) and result.revision and not result.halt:
        index = len(task.view.results)
        task.requests = tuple(
            replace(request, version=result.revision)
            if i > index
            and isinstance(request, RecompileDocument)
            and request.version == current.version
            else request
            for i, request in enumerate(task.requests)
        )
    results = (*task.view.results, result)
    manager._update(
        task,
        results=results,
        completed_stages=tuple(
            dict.fromkeys(
                (
                    *task.view.completed_stages,
                    *(stage for unit in result.import_units for stage in unit.completed_stages),
                )
            )
        ),
        error=result.error or task.view.error,
        text=result.output or task.view.text,
        model_usage=model_usage,
        text_truncated=task.view.text_truncated
        or (
            attempt.terminal_sequence is not None
            and attempt.terminal_sequence != attempt.last_sequence
        ),
    )
    emit_unit_finished(manager.event_bus, task.view, result)
    if exitcode != 0:
        manager._update(
            task,
            state="interrupted",
            stage="interrupted",
            error="Business result retained; worker exited abnormally",
        )
    elif task.view.stop_requested or result.status == "stopped":
        manager._update(task, state="stopped", stage="stopped")
    elif result.halt:
        manager._update(task, state="blocked", stage="blocked", error=result.error)
    elif result.output_state == "unavailable":
        manager._update(
            task,
            state="partial",
            stage="output-unavailable",
            error="Execution confirmed; answer unavailable. Remaining units stopped.",
        )
    elif len(results) == task.view.total:
        failed = any(row.status == "failed" for row in results)
        blocked = any(row.status == "blocked" for row in results)
        state = (
            "partial"
            if (failed or blocked) and task.view.succeeded
            else "failed"
            if failed
            else "blocked"
            if blocked
            else "completed"
        )
        if any(row.status == "partial" for row in results):
            state = "partial"
        if result.status == "stopped":
            state = "stopped"
        manager._update(task, state=state, stage=state)
    elif task.view.stop_requested or result.status == "stopped":
        manager._update(task, state="stopped", stage="stopped")
    else:
        task.wait_delay = 0.25
        manager._update(task, state="queued", stage="queued", text="")
        manager._pending.append(task.view.id)


def scheduler_loop(manager: TaskManager) -> None:
    """Main background thread loop driving active workers and pending tasks."""
    from ultrakb.mutation import RecoveryRequired

    while True:
        usage_updates = []
        finished = []
        with manager._condition:
            for task_id, attempt in list(manager._active.items()):
                task = manager._tasks[task_id]
                manager._control(task, attempt)
                latest_usage = manager._progress(task, attempt)
                if not attempt.process.is_alive():
                    manager._control(task, attempt)
                    final_usage = manager._progress(task, attempt)
                    if final_usage is not None:
                        latest_usage = final_usage
                    if latest_usage is None:
                        finished.append((task, attempt))
                if latest_usage is not None:
                    usage_updates.append((task, attempt, latest_usage))
            for _ in range(len(manager._pending)):
                if len(manager._active) >= manager.max_workers:
                    break
                manager._pending = deque(
                    sorted(
                        manager._pending,
                        key=lambda identity: bool(
                            manager._tasks[identity].requests
                            and isinstance(manager._tasks[identity].requests[0], RunPendingJob)
                        ),
                    )
                )
                task_id = manager._pending.popleft()
                task = manager._tasks[task_id]
                if task.view.state in TERMINAL:
                    continue
                busy = any(a.identity.kb_dir == task.view.kb_dir for a in manager._active.values())
                if busy or time.monotonic() < task.ready_at:
                    manager._pending.append(task_id)
                    continue
                manager._start(task)
            if manager._closing and not manager._active and not manager._pending:
                try:
                    manager._preparations.cleanup()
                except OSError:
                    logger.warning("Temporary task directory cleanup failed")
                return
        for task, attempt, latest_usage in usage_updates:
            from ultrakb.lifecycle import expected_generation, read_lifecycle
            from ultrakb.llm_usage import merge_usage_receipts

            root = Path(task.view.kb_dir)
            try:
                with (
                    expected_generation(root, attempt.identity.generation),
                    read_lifecycle(root),
                ):
                    model_usage = merge_usage_receipts(
                        root,
                        [*(result.model_usage for result in task.view.results), latest_usage],
                    )
            except (FileNotFoundError, ValueError, RecoveryRequired):
                continue
            with manager._condition:
                if manager._active.get(task.view.id) is attempt:
                    manager._update(task, persist=False, model_usage=model_usage)
        for task, attempt in finished:
            from ultrakb.application.task_usage import task_usage_receipt
            from ultrakb.lifecycle import expected_generation, read_lifecycle

            root = Path(task.view.kb_dir)
            receipt = read_receipt(manager.receipt_dir, attempt.identity)
            receipts = [
                *(result.model_usage for result in task.view.results),
                receipt.model_usage if receipt else None,
            ]
            try:
                with (
                    expected_generation(root, attempt.identity.generation),
                    read_lifecycle(root),
                ):
                    model_usage = task_usage_receipt(
                        root, task.view.id, receipts=[value for value in receipts if value]
                    )
            except (FileNotFoundError, ValueError, RecoveryRequired):
                model_usage = None
            model_usage = model_usage or task.view.model_usage
            with manager._condition:
                if manager._active.get(task.view.id) is attempt:
                    manager._finish(task, attempt, model_usage=model_usage)
        with manager._condition:
            manager._condition.wait(0.025)


__all__ = [
    "_Attempt",
    "_Task",
    "drain_progress",
    "emit_task_updated",
    "emit_unit_finished",
    "finish_attempt",
    "load_task_history",
    "persist_task",
    "poll_control",
    "scheduler_loop",
    "send_stop",
    "start_attempt",
]
