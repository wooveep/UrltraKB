"""Worker scheduling, IPC polling, receipt reconciliation, and EventBus hooks.

Extracted from :mod:`ultrakb.runtime.tasks` so ``tasks.py`` stays compact and
readable while preserving the exact spawn-worker protocol and durability rules.
Collaborates strictly through :class:`TaskManager`'s public collaborator API.
"""

from __future__ import annotations

import json
import logging
import queue
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ultrakb.config_state import ConfigSnapshot
from ultrakb.locks import atomic_write_json
from ultrakb.runtime.events import EventProgress, EventUsage, RuntimeEventType
from ultrakb.runtime.recognition_batch import prepare_batch
from ultrakb.runtime.records import (
    TaskView,
    UnitIdentity,
    UnitResult,
    read_receipt,
)
from ultrakb.runtime.requests import RecompileDocument, UnitRequest
from ultrakb.validation_policy import PipelineStage

if TYPE_CHECKING:
    from ultrakb.runtime.event_bus import RuntimeEventBus
    from ultrakb.runtime.tasks import TaskManager

logger = logging.getLogger(__name__)

_STAGE_MAP: dict[str, PipelineStage] = {
    "preparing": PipelineStage.ACQUIRING,
    "acquiring": PipelineStage.ACQUIRING,
    "waiting-input": PipelineStage.ACQUIRING,
    "import.freeze.v1": PipelineStage.ACQUIRING,
    "import.preflight.v1": PipelineStage.ACQUIRING,
    "import.admit.v1": PipelineStage.ACQUIRING,
    "converting": PipelineStage.PARSING,
    "parsing": PipelineStage.PARSING,
    "import.process.v1": PipelineStage.PARSING,
    "import.reprocess.v1": PipelineStage.PARSING,
    "import.retain_original.v1": PipelineStage.PARSING,
    "workbook.inventory.v1": PipelineStage.PARSING,
    "worksheet.normalize.v1": PipelineStage.PARSING,
    "worksheet.validate.v1": PipelineStage.PARSING,
    "indexing": PipelineStage.INDEXING,
    "compile.inputs.v1": PipelineStage.INDEXING,
    "compiling_summary": PipelineStage.COMPILING_SUMMARY,
    "compile.summary": PipelineStage.COMPILING_SUMMARY,
    "summary": PipelineStage.COMPILING_SUMMARY,
    "compiling": PipelineStage.COMPILING_PAGES,
    "compiling_pages": PipelineStage.COMPILING_PAGES,
    "compile.generate.v1": PipelineStage.COMPILING_PAGES,
    "compile.validate.v1": PipelineStage.COMPILING_PAGES,
    "compile.persist.v1": PipelineStage.COMPILING_PAGES,
    "committed": PipelineStage.PUBLISHING,
    "publishing": PipelineStage.PUBLISHING,
    "saving": PipelineStage.PUBLISHING,
    "knowledge.publish.v1": PipelineStage.PUBLISHING,
    "wiki.sync.v1": PipelineStage.PUBLISHING,
    "execution.cleanup.v1": PipelineStage.PUBLISHING,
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
    validation_mode: str | None = None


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


def apply_validation_mode_override(
    snapshot: ConfigSnapshot, validation_mode: str
) -> ConfigSnapshot:
    """Return a copy of ``snapshot`` with ``effective.validation_mode`` overridden."""
    from ultrakb.validation_policy import parse_validation_mode

    resolved = parse_validation_mode(validation_mode).value
    values = snapshot.values()
    effective = dict(values.get("effective", {}))
    effective["validation_mode"] = resolved
    sources = dict(values.get("sources", {}))
    sources["validation_mode"] = "task"
    values["effective"] = effective
    values["sources"] = sources
    return ConfigSnapshot(
        kb_dir=snapshot.kb_dir,
        id=snapshot.id,
        _payload=json.dumps(values, ensure_ascii=False),
    )


def _kb_id_for_view(view: TaskView) -> str:
    return view.kb or Path(view.kb_dir).name or view.kb_dir


def _usage_from_dict(raw: dict[str, Any] | None) -> EventUsage | None:
    if not isinstance(raw, dict):
        return None
    from ultrakb.runtime.event_bus import extract_usage_counts

    counts = extract_usage_counts(raw)
    if counts is None:
        return None
    return EventUsage(
        prompt_tokens=counts.get("prompt_tokens", 0),
        completion_tokens=counts.get("completion_tokens", 0),
        calls=counts.get("calls", 0),
    )


def _progress_from_dict(raw: dict[str, Any] | None) -> EventProgress | None:
    if not isinstance(raw, dict):
        return None
    current = raw.get("current")
    if type(current) is not int or current < 0:
        return None
    total = raw.get("total")
    if total is not None and (type(total) is not int or total < current):
        total = current
    unit = raw.get("unit") if isinstance(raw.get("unit"), str) and raw.get("unit") else "pages"
    percent = raw.get("percent")
    if percent is None and total is not None and total > 0:
        percent = round((current / total) * 100.0, 2)
    return EventProgress(current=current, total=total, unit=unit, percent=percent)


def _stage_from_value(raw: Any) -> PipelineStage | None:
    if isinstance(raw, PipelineStage):
        return raw
    if not isinstance(raw, str):
        return None
    if raw in _STAGE_MAP:
        return _STAGE_MAP[raw]
    try:
        return PipelineStage(raw)
    except ValueError:
        return None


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
) -> None:
    """Publish a ``unit.finished`` event after a unit receipt is confirmed."""
    if event_bus is None:
        return
    try:
        event_bus.publish(
            RuntimeEventType.UNIT_FINISHED,
            kb_id=_kb_id_for_view(view),
            task_id=view.id,
            source_id=result.source_id,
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
    from ultrakb.runtime.history import restore_page_retries, with_retained_usage
    from ultrakb.validation_policy import parse_validation_mode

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
            requests = restore_page_retries(saved.get("page_retry_requests"), view, identities)
            saved_state = saved["view"]["state"]
            queued_retry = (
                bool(requests)
                and len(results) < view.total
                and (
                    (
                        saved_state in {"queued", "waiting"}
                        and saved.get("page_retry_queued") is True
                    )
                    or (
                        saved_state == "stopped"
                        and view.processes_reaped
                        and not view.pending_stops
                    )
                )
            )
            view = replace(view, results=tuple(results), queued_retry_recoverable=queued_retry)
            view = with_retained_usage(view, results)
            if view.state == "interrupted" and len(results) == view.total:
                view = replace(
                    view,
                    stage="results-confirmed",
                    error="Business results confirmed; previous process cleanup is unverified",
                )
            mode = saved.get("validation_mode") if requests else None
            tasks[view.id] = _Task(
                view,
                requests,
                identities,
                validation_mode=parse_validation_mode(mode).value if mode is not None else None,
                require_verified_connection=saved.get("require_verified_connection") is True,
            )
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return tasks


def persist_task(history_dir: Path, task: _Task, *, dispatching: bool = False) -> None:
    """Atomically write the task summary and unit identities."""
    from ultrakb.runtime.history import retained_page_retries

    record: dict[str, Any] = {
        "view": task.view.summary(),
        "identities": [asdict(i) for i in task.identities],
    }
    if requests := retained_page_retries(task.requests):
        record.update(
            page_retry_requests=[asdict(request) for request in requests],
            page_retry_queued=not dispatching and task.view.state in {"queued", "waiting"},
            validation_mode=task.validation_mode,
            require_verified_connection=task.require_verified_connection,
        )
    atomic_write_json(history_dir / f"{task.view.id}.json", record)


def start_attempt(manager: TaskManager, task: _Task) -> None:
    """Spawn a fresh worker process for the next uncompleted unit of ``task``."""
    import ultrakb.runtime.tasks as tasks_module
    from ultrakb.runtime.history import retained_page_retries

    if not prepare_batch(task, manager.update_task):
        return
    index = len(task.view.results)
    identity = task.identities[index]
    request = task.requests[index]
    try:
        if retained_page_retries(task.requests):
            # Mark the launch before the child can start any paid work.
            persist_task(manager.history_dir, task, dispatching=True)
        process, parent, events = manager.spawn_worker_process(
            identity,
            target=tasks_module.run_unit,
            args_factory=lambda child, queue_obj, prepared_dir: (
                request,
                identity,
                task.snapshot,
                manager.receipt_dir,
                child,
                queue_obj,
                prepared_dir,
                task.view.retry_of,
                task.require_verified_connection,
                task.config_location,
                task.recognition_batch.owner if task.recognition_batch else None,
                task.validation_mode,
            ),
        )
    except Exception:
        manager.update_task(task, state="failed", stage="failed", error="Worker could not start")
        manager.discard_task_inputs(task.view.id)
        return
    manager.register_active_attempt(
        task,
        _Attempt(process, parent, events, identity),
        request=request,
    )


def send_stop(manager: TaskManager, task: _Task, attempt: _Attempt) -> None:
    if not attempt.stop_sent:
        try:
            attempt.control.send("stop")
        except (OSError, EOFError):
            pass
        attempt.stop_sent = True
        manager.update_task(task, state="stopping", stage="stopping")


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
            manager.update_task(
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
                manager.update_task(task, persist=False, text_truncated=True)


def _stage_label_for(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    from ultrakb.runtime.task_status import _KNOWLEDGE_STAGES, STAGES

    return STAGES.get(raw) or _KNOWLEDGE_STAGES.get(raw) or raw


def _active_unit_identity(view: TaskView, data: dict[str, Any]) -> tuple[str, str | None]:
    source_id = data.get("source_id")
    if isinstance(source_id, str) and source_id.strip():
        resolved_id = source_id.strip()
    else:
        resolved_id = f"unit-{len(view.results)}"
    raw_source = data.get("source") or view.current_source
    name = Path(raw_source).name if isinstance(raw_source, str) and raw_source.strip() else None
    return resolved_id, name


def _forward_progress_event(
    event_bus: RuntimeEventBus | None,
    view: TaskView,
    data: dict[str, Any],
) -> None:
    if event_bus is None:
        return
    kind = data.get("event")
    kb_id = _kb_id_for_view(view)
    unit_id, unit_name = _active_unit_identity(view, data)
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
            diag = data["data"]
            event_bus.publish(
                RuntimeEventType.UNIT_DIAGNOSTIC,
                kb_id=kb_id,
                task_id=view.id,
                source_id=unit_id,
                stage=_stage_from_value(data.get("stage") or diag.get("stage")),
                message=diag.get("message") if isinstance(diag.get("message"), str) else None,
                diagnostic=diag,
                payload={"name": unit_name} if unit_name else None,
            )
        elif kind == "page_completed":
            detail = dict(data["data"]) if isinstance(data.get("data"), dict) else {}
            if unit_name:
                detail.setdefault("name", unit_name)
            progress = _progress_from_dict(
                data.get("progress") if isinstance(data.get("progress"), dict) else detail
            )
            event_bus.publish(
                RuntimeEventType.UNIT_PAGE_COMPLETED,
                kb_id=kb_id,
                task_id=view.id,
                source_id=unit_id,
                stage=_stage_from_value(data.get("stage")) or PipelineStage.COMPILING_PAGES,
                message=data.get("message") if isinstance(data.get("message"), str) else None,
                progress=progress,
                payload=detail or None,
            )
        elif kind == "heartbeat":
            detail = dict(data["data"]) if isinstance(data.get("data"), dict) else {}
            if unit_name:
                detail.setdefault("name", unit_name)
            raw_stage = data.get("stage") or view.stage
            usage = _usage_from_dict(data.get("usage") or view.usage)
            event_bus.publish(
                RuntimeEventType.UNIT_HEARTBEAT,
                kb_id=kb_id,
                task_id=view.id,
                source_id=unit_id,
                stage=_stage_from_value(raw_stage),
                status=view.state,
                message=_stage_label_for(raw_stage),
                usage=usage,
                payload=detail or None,
            )
        elif kind == "activity" and isinstance(data.get("data"), dict):
            detail = data["data"]
            raw_stage = detail.get("stage")
            mapped = _stage_from_value(raw_stage)
            if detail.get("status") == "started" and mapped is not None:
                event_bus.publish(
                    RuntimeEventType.UNIT_STAGE,
                    kb_id=kb_id,
                    task_id=view.id,
                    source_id=unit_id,
                    stage=mapped,
                    status="RUNNING",
                    message=_stage_label_for(raw_stage),
                    payload={
                        "name": unit_name,
                        "source": view.current_source,
                        "raw_stage": raw_stage,
                    },
                )
        elif "stage" in data:
            mapped = _stage_from_value(data["stage"])
            if mapped is not None:
                event_bus.publish(
                    RuntimeEventType.UNIT_STAGE,
                    kb_id=kb_id,
                    task_id=view.id,
                    source_id=unit_id,
                    stage=mapped,
                    status="RUNNING",
                    message=_stage_label_for(data["stage"]),
                    payload={
                        "name": unit_name,
                        "source": data.get("source") or view.current_source,
                        "raw_stage": data["stage"],
                    },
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
            manager.update_task(task, persist=False, compile_work=data["data"])
            continue
        if data.get("event") in {"model_usage", "model_usage_progress"}:
            latest_usage = data["data"]
            if truncated != task.view.text_truncated:
                manager.update_task(task, persist=False, text_truncated=truncated)
            continue
        if data.get("event") in {"diagnostic", "page_completed", "heartbeat"}:
            if truncated != task.view.text_truncated:
                manager.update_task(task, persist=False, text_truncated=truncated)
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
        manager.update_task(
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
    manager.release_active_attempt(task.view.id)
    manager.update_task(task, processes_reaped=True, activities=())
    if attempt.deferred and exitcode == 0:
        if task.view.stop_requested:
            manager.update_task(task, state="stopped", stage="stopped")
            manager.discard_task_inputs(task.view.id)
        else:
            task.ready_at = time.monotonic() + task.wait_delay
            task.wait_delay = min(2, task.wait_delay * 2)
            manager.update_task(
                task,
                state="waiting",
                stage="waiting-input" if attempt.deferred_reason == "input" else "waiting",
            )
            manager.enqueue_task(task.view.id)
        return
    manager.discard_task_inputs(task.view.id, attempt.identity.unit_id)
    receipt = read_receipt(manager.receipt_dir, attempt.identity)
    if receipt is None or attempt.unconfirmed:
        manager.update_task(
            task,
            state="interrupted",
            stage="unconfirmed",
            error="Worker result could not be confirmed; remaining units were not started",
            text=attempt.result.output if attempt.result else task.view.text,
            model_usage=model_usage or task.view.model_usage,
        )
        return
    result = receipt
    # Round-tripping the receipt through JSON converts nested context tuples to lists.
    if attempt.result is not None and json.dumps(
        attempt.result.summary(), sort_keys=True
    ) == json.dumps(receipt.summary(), sort_keys=True):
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
    manager.update_task(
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
        manager.update_task(
            task,
            state="interrupted",
            stage="interrupted",
            error="Business result retained; worker exited abnormally",
        )
    elif task.view.stop_requested or result.status == "stopped":
        manager.update_task(task, state="stopped", stage="stopped")
    elif result.halt:
        manager.update_task(task, state="blocked", stage="blocked", error=result.error)
    elif result.output_state == "unavailable":
        manager.update_task(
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
        manager.update_task(task, state=state, stage=state)
    elif task.view.stop_requested or result.status == "stopped":
        manager.update_task(task, state="stopped", stage="stopped")
    else:
        task.wait_delay = 0.25
        manager.update_task(task, state="queued", stage="queued", text="")
        manager.enqueue_task(task.view.id)


def scheduler_loop(manager: TaskManager) -> None:
    """Main background thread loop driving active workers and pending tasks."""
    from ultrakb.mutation import RecoveryRequired

    while True:
        usage_updates, finished, should_exit = manager.poll_scheduler_tick()
        if should_exit:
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
            manager.apply_usage_update(task, attempt, model_usage)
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
            manager.complete_attempt(task, attempt, model_usage)
        manager.wait_scheduler_tick(0.025)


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
