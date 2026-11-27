"""Bounded spawn scheduling independent of windows and progress observers."""

from __future__ import annotations

import logging
import multiprocessing as mp
import shutil
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal, Sequence

from ultrakb.runtime.event_bus import RuntimeEventBus
from ultrakb.runtime.input_store import InputStore
from ultrakb.runtime.recognition_batch import finish_batch
from ultrakb.runtime.records import (
    TERMINAL,
    PendingStop,
    TaskExclusion,
    TaskView,
    UnitIdentity,
)
from ultrakb.runtime.requests import REQUEST_TYPES, RunPendingJob, UnitRequest
from ultrakb.runtime.scheduler import (
    _Attempt as _Attempt,
)
from ultrakb.runtime.scheduler import (
    _Task as _Task,
)
from ultrakb.runtime.scheduler import (
    drain_progress,
    emit_task_updated,
    finish_attempt,
    load_task_history,
    persist_task,
    poll_control,
    scheduler_loop,
    send_stop,
    start_attempt,
)
from ultrakb.runtime.worker import run_unit as run_unit
from ultrakb.validation_policy import parse_validation_mode

logger = logging.getLogger(__name__)


class TaskManager:
    """Submit explicit units, observe immutable views, and stop at safe boundaries.

    Each unit gets a fresh spawn child. A batch yields between units and keeps
    its acknowledged configuration only in memory. History never starts work.
    ``wait``/``join`` are for non-UI callers; Sidecar SSE observes via ``event_bus``.
    """

    def __init__(
        self,
        *,
        history_dir: Path,
        max_workers: int = 2,
        require_verified_connection: bool = False,
        event_bus: RuntimeEventBus | None = None,
    ) -> None:
        if not 1 <= max_workers <= 8:
            raise ValueError("Worker limit must be between 1 and 8")
        self.history_dir = history_dir.expanduser().resolve()
        self.receipt_dir = self.history_dir / "units"
        self._preparations = InputStore(self.history_dir)
        self.max_workers = max_workers
        self.require_verified_connection = require_verified_connection
        self.event_bus = event_bus
        self._context = mp.get_context("spawn")
        self._condition = threading.Condition(threading.RLock())
        self._tasks: dict[str, _Task] = {}
        self._pending: deque[str] = deque()
        self._active: dict[str, _Attempt] = {}
        self._clearing: set[str] = set()
        self._stopping_controls: set[str] = set()
        self._accepting = True
        self._closing = False
        self._load_history()
        self._thread = threading.Thread(target=self._run, name="ultrakb-tasks", daemon=False)
        self._thread.start()

    def _load_history(self) -> None:
        if not self.history_dir.is_dir():
            return
        self._tasks.update(load_task_history(self.history_dir, self.receipt_dir))

    def _persist(self, task: _Task) -> None:
        self.history_dir.mkdir(parents=True, exist_ok=True)
        persist_task(self.history_dir, task)

    def update_task(self, task: _Task, *, persist: bool = True, **values: Any) -> None:
        """Apply a view transition, persist summary when requested, and notify observers."""
        prev_state = task.view.state
        prev_stage = task.view.stage
        prev_results = len(task.view.results)
        task.view = replace(task.view, **values)
        finish_batch(task)
        if persist:
            try:
                self._persist(task)
            except OSError:
                task.view = replace(
                    task.view, error="Task history could not be saved", stop_requested=True
                )
        if self.event_bus is not None and (
            task.view.state != prev_state
            or task.view.stage != prev_stage
            or len(task.view.results) != prev_results
        ):
            emit_task_updated(self.event_bus, task.view)
        self._condition.notify_all()

    def _update(self, task: _Task, *, persist: bool = True, **values: Any) -> None:
        self.update_task(task, persist=persist, **values)

    @staticmethod
    def request_source(request: UnitRequest) -> str | None:
        from ultrakb.runtime.requests import ImportFile, ImportUrl

        if isinstance(request, ImportFile):
            return request.source
        if isinstance(request, ImportUrl):
            return request.url
        return None

    @staticmethod
    def _request_source(request: UnitRequest) -> str | None:
        return TaskManager.request_source(request)

    def spawn_worker_process(
        self,
        identity: UnitIdentity,
        *,
        target: Callable[..., Any],
        args_factory: Callable[[Any, Any, Path], tuple[Any, ...]],
    ) -> tuple[Any, Any, Any]:
        """Allocate IPC channels and spawn one isolated worker process."""
        parent, child = self._context.Pipe()
        events = self._context.Queue(maxsize=128)
        prepared_dir = Path(self._preparations.name) / identity.task_id / identity.unit_id
        process = self._context.Process(
            target=target,
            args=args_factory(child, events, prepared_dir),
            name=f"ultrakb-unit-{identity.task_id[:8]}-{identity.unit_id}",
        )
        try:
            prepared_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            process.start()
        except Exception:
            parent.close()
            events.close()
            raise
        finally:
            child.close()
        return process, parent, events

    def register_active_attempt(
        self,
        task: _Task,
        attempt: _Attempt,
        *,
        request: UnitRequest,
    ) -> None:
        """Record a running worker attempt and publish its initial running state."""
        self._active[task.view.id] = attempt
        self.update_task(
            task,
            state="running",
            stage="preparing",
            processes_reaped=False,
            current_source=self.request_source(request),
        )

    def release_active_attempt(self, task_id: str) -> None:
        """Remove a reaped worker attempt from the active slot table."""
        self._active.pop(task_id, None)

    def enqueue_task(self, task_id: str) -> None:
        """Place ``task_id`` back onto the pending scheduling queue."""
        self._pending.append(task_id)

    def poll_scheduler_tick(
        self,
    ) -> tuple[list[tuple[_Task, _Attempt, dict[str, Any]]], list[tuple[_Task, _Attempt]], bool]:
        """Advance active attempts, launch eligible pending tasks, and detect shutdown exit."""
        usage_updates: list[tuple[_Task, _Attempt, dict[str, Any]]] = []
        finished: list[tuple[_Task, _Attempt]] = []
        with self._condition:
            for task_id, attempt in list(self._active.items()):
                task = self._tasks[task_id]
                self._control(task, attempt)
                latest_usage = self._progress(task, attempt)
                if not attempt.process.is_alive():
                    self._control(task, attempt)
                    final_usage = self._progress(task, attempt)
                    if final_usage is not None:
                        latest_usage = final_usage
                    if latest_usage is None:
                        finished.append((task, attempt))
                if latest_usage is not None:
                    usage_updates.append((task, attempt, latest_usage))
            for _ in range(len(self._pending)):
                if len(self._active) >= self.max_workers:
                    break
                self._pending = deque(
                    sorted(
                        self._pending,
                        key=lambda identity: bool(
                            self._tasks[identity].requests
                            and isinstance(self._tasks[identity].requests[0], RunPendingJob)
                        ),
                    )
                )
                task_id = self._pending.popleft()
                task = self._tasks[task_id]
                if task.view.state in TERMINAL:
                    continue
                busy = any(a.identity.kb_dir == task.view.kb_dir for a in self._active.values())
                if busy or time.monotonic() < task.ready_at:
                    self._pending.append(task_id)
                    continue
                self._start(task)
            if self._closing and not self._active and not self._pending:
                try:
                    self._preparations.cleanup()
                except OSError:
                    logger.warning("Temporary task directory cleanup failed")
                return usage_updates, finished, True
        return usage_updates, finished, False

    def apply_usage_update(self, task: _Task, attempt: _Attempt, model_usage: Any) -> None:
        """Attach a merged live usage receipt if ``attempt`` is still active."""
        with self._condition:
            if self._active.get(task.view.id) is attempt:
                self.update_task(task, persist=False, model_usage=model_usage)

    def complete_attempt(self, task: _Task, attempt: _Attempt, model_usage: Any) -> None:
        """Finalize a terminated worker attempt if it is still registered as active."""
        with self._condition:
            if self._active.get(task.view.id) is attempt:
                self._finish(task, attempt, model_usage=model_usage)

    def wait_scheduler_tick(self, timeout: float = 0.025) -> None:
        """Sleep briefly on the scheduler condition until state changes or ``timeout`` elapses."""
        with self._condition:
            self._condition.wait(timeout)

    def submit(
        self,
        kb_dir: Path,
        requests: Sequence[UnitRequest],
        *,
        retry_of: str | None = None,
        require_verified_connection: bool = False,
        not_applicable: Sequence[TaskExclusion] = (),
        validation_mode: Literal["lenient", "strict"] | None = None,
        expected_kb_generation: str | None = None,
    ) -> str:
        from ultrakb.config_registry import kb_name_for_path
        from ultrakb.lifecycle import KnowledgeBaseRemoved, current_generation

        root = kb_dir.expanduser().resolve()
        generation = current_generation(root)
        if expected_kb_generation is not None and generation != expected_kb_generation:
            raise KnowledgeBaseRemoved("Knowledge base changed before the queued task was accepted")
        units = tuple(requests)
        if not units or len(units) > 10000 or not all(isinstance(r, REQUEST_TYPES) for r in units):
            raise ValueError("Submit 1–10000 supported execution requests")
        if not (root / ".ultrakb/config.yaml").is_file():
            raise ValueError("Open a knowledge base before submitting work")
        resolved_mode: str | None = (
            parse_validation_mode(validation_mode).value if validation_mode is not None else None
        )
        kb_name = kb_name_for_path(root)
        with self._condition:
            if not self._accepting:
                raise RuntimeError("Application is no longer accepting work")
            predecessor = self._tasks.get(retry_of) if retry_of is not None else None
            if predecessor is not None:
                if resolved_mode is None:
                    resolved_mode = predecessor.validation_mode
                require_verified_connection |= predecessor.require_verified_connection
            task_id = uuid.uuid4().hex
            view = TaskView(
                task_id,
                str(root),
                type(units[0]).__name__,
                "queued",
                "queued",
                len(units),
                (),
                False,
                True,
                retry_of=retry_of,
                not_applicable=tuple(not_applicable),
                current_source=self.request_source(units[0]),
                kb=kb_name,
            )
            task = _Task(
                view,
                units,
                tuple(
                    UnitIdentity.create(task_id, i, str(root), r, generation=generation)
                    for i, r in enumerate(units)
                ),
                require_verified_connection=(
                    require_verified_connection or self.require_verified_connection
                ),
                config_location=self._config_location(),
                validation_mode=resolved_mode,
            )
            self._persist(task)
            self._tasks[task_id] = task
            self._pending.append(task_id)
            emit_task_updated(self.event_bus, view)
            self._condition.notify_all()
            return task_id

    def get(self, task_id: str) -> TaskView:
        with self._condition:
            return self._tasks[task_id].view

    def get_validation_mode(self, task_id: str) -> str | None:
        """Return the task-level ``validation_mode`` override if configured."""
        with self._condition:
            return self._tasks[task_id].validation_mode

    @staticmethod
    def _config_location() -> tuple[Path, Path]:
        from ultrakb import config

        return config.GLOBAL_CONFIG_DIR, config.GLOBAL_CONFIG_PATH

    def tasks(self) -> tuple[TaskView, ...]:
        with self._condition:
            return tuple(task.view for task in self._tasks.values())

    def has_work(self, kb_dir: Path) -> bool:
        """This instance's queued execution or live handles, excluding old summaries."""
        root = str(kb_dir.expanduser().resolve())
        with self._condition:
            return any(attempt.identity.kb_dir == root for attempt in self._active.values()) or any(
                task.view.kb_dir == root
                and (task.view.state not in TERMINAL or task.view.pending_stops)
                for task in self._tasks.values()
            )

    def has_only_concurrent_import_work(self, kb_dir: Path) -> bool:
        """Whether live/queued tasks for ``kb_dir`` are exclusively MVCC-safe imports/retries."""
        concurrent_safe = frozenset(
            {
                "ImportFile",
                "ImportUrl",
                "RetrySource",
                "RetryWorksheet",
                "ReprocessSource",
                "RecompileDocument",
                "RefreshKnowledge",
            }
        )
        root = str(kb_dir.expanduser().resolve())
        with self._condition:
            active_views = [
                task.view
                for task in self._tasks.values()
                if task.view.kb_dir == root
                and (
                    task.view.id in self._active
                    or task.view.state not in TERMINAL
                    or task.view.pending_stops
                )
            ]
        return bool(active_views) and all(
            view.operation in concurrent_safe for view in active_views
        )

    def retry_inputs(
        self, task_id: str
    ) -> tuple[TaskView, tuple[UnitRequest, ...], tuple[UnitIdentity, ...]]:
        """Copy terminal task facts for read-only review outside the scheduler lock."""
        with self._condition:
            if task_id in self._clearing:
                raise ValueError("所选任务正在清理历史，请稍后再试")
            task = self._tasks[task_id]
            if (
                task_id in self._active
                or task.view.state not in TERMINAL
                or task.view.pending_stops
            ):
                raise ValueError("请等待任务结束并完成进程回收")
            return task.view, task.requests, task.identities

    def clear_history(self, task_ids: Sequence[str]) -> None:
        """Remove selected closed summaries/receipts; never touch KB artifacts."""
        ids = set(task_ids)
        with self._condition:
            for task_id in ids:
                self.retry_inputs(task_id)
            self._clearing.update(ids)
        removed = set()
        try:
            for task_id in ids:
                receipts = self.receipt_dir / task_id
                if receipts.is_symlink():
                    receipts.unlink()
                elif receipts.exists():
                    shutil.rmtree(receipts)
                (self.history_dir / f"{task_id}.json").unlink(missing_ok=True)
                removed.add(task_id)
        finally:
            with self._condition:
                for task_id in removed:
                    del self._tasks[task_id]
                self._clearing.difference_update(ids)
                self._pending = deque(
                    task_id for task_id in self._pending if task_id in self._tasks
                )
                self._condition.notify_all()

    def stop(
        self,
        task_id: str,
        *,
        schedule_control: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        pending_stops = []
        with self._condition:
            task = self._tasks[task_id]
            if task_id in self._stopping_controls:
                return
            if task.view.state in TERMINAL and not task.view.pending_stops:
                return

            for index, request in enumerate(task.requests):
                if isinstance(request, RunPendingJob) and index >= len(task.view.results):
                    pending_stops.append(
                        PendingStop(
                            request.job_id,
                            request.dispatch_id,
                            task.identities[index].generation,
                            request.view_id,
                        )
                    )
            stops = task.view.pending_stops or tuple(pending_stops)
            if stops:
                self._stopping_controls.add(task_id)
            self.update_task(task, stop_requested=True, pending_stops=stops)
            if attempt := self._active.get(task_id):
                self._send_stop(task, attempt)
            if task_id not in self._active and task.view.state not in TERMINAL:
                self.update_task(task, state="stopped", stage="stopped")
                self.discard_task_inputs(task_id)
        from ultrakb.runtime.pending_control import confirm_stops

        def persist_controls() -> None:
            try:
                confirm_stops(Path(task.view.kb_dir), stops)
            except Exception as error:
                with self._condition:
                    self._stopping_controls.discard(task_id)
                    self.update_task(
                        task,
                        stage="stop-unconfirmed",
                        error=f"Pending stop not confirmed: {error}",
                    )
                raise
            with self._condition:
                self._stopping_controls.discard(task_id)
                self.update_task(
                    task,
                    pending_stops=(),
                    stage=task.view.state
                    if task.view.stage == "stop-unconfirmed" and task.view.state in TERMINAL
                    else task.view.stage,
                    error=None if task.view.stage == "stop-unconfirmed" else task.view.error,
                )

        if stops:
            if schedule_control is None:
                persist_controls()
            else:
                schedule_control(persist_controls)

    def release_input_wait(self, task_id: str) -> bool:
        """Return a never-started watch input to its bounded candidate scan."""
        with self._condition:
            task = self._tasks[task_id]
            if (
                task_id in self._active
                or task.view.started_at is not None
                or task.view.state != "waiting"
                or task.view.stage != "waiting-input"
            ):
                return False
            self.update_task(task, state="stopped", stage="input-returned-to-watch")
            self.discard_task_inputs(task_id)
            return True

    def discard_task_inputs(self, task_id: str, unit_id: str | None = None) -> None:
        """Remove temporary prepared inputs for a task or unit."""
        if not self._preparations.initialized:
            return
        root = Path(self._preparations.name) / task_id
        if unit_id is not None:
            root /= unit_id
        try:
            if root.exists():
                shutil.rmtree(root)
        except OSError:
            logger.warning("Temporary task input cleanup failed")
            self.update_task(
                self._tasks[task_id], error="Temporary task input could not be removed"
            )

    def _discard_inputs(self, task_id: str, unit_id: str | None = None) -> None:
        self.discard_task_inputs(task_id, unit_id)

    def wait(self, task_id: str, *, timeout: float = 60) -> TaskView:
        deadline = time.monotonic() + timeout
        with self._condition:
            while True:
                view = self._tasks[task_id].view
                if view.state in TERMINAL and task_id not in self._active:
                    return view
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Task remains {view.state}; no automatic termination")
                self._condition.wait(min(remaining, 0.1))

    def shutdown(
        self,
        *,
        stop: bool = False,
        schedule_control: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        with self._condition:
            self._accepting = False
            self._closing = True
            pending = (
                [
                    task.id
                    for task in self.tasks()
                    if task.state not in TERMINAL or task.pending_stops
                ]
                if stop
                else []
            )
            self._condition.notify_all()
        controls: list[Callable[[], None]] = []
        for task_id in pending:
            self.stop(task_id, schedule_control=controls.append)
        for control in controls:
            control() if schedule_control is None else schedule_control(control)

    def join(self, timeout: float | None = None) -> bool:
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _start(self, task: _Task) -> None:
        start_attempt(self, task)

    def _send_stop(self, task: _Task, attempt: _Attempt) -> None:
        send_stop(self, task, attempt)

    def _control(self, task: _Task, attempt: _Attempt) -> None:
        poll_control(self, task, attempt)

    def _progress(self, task: _Task, attempt: _Attempt) -> dict[str, Any] | None:
        return drain_progress(self, task, attempt)

    def _finish(self, task: _Task, attempt: _Attempt, *, model_usage: Any = None) -> None:
        finish_attempt(self, task, attempt, model_usage=model_usage)

    def _run(self) -> None:
        scheduler_loop(self)
