"""Confirm native stop deliveries and dispatch durable pending jobs without Qt."""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ultrakb.application.pending import claim_pending_job, stop_pending_job
from ultrakb.application.views import view_scope
from ultrakb.lifecycle import KnowledgeBaseRemoved, expected_generation
from ultrakb.runtime.events import RuntimeEventType
from ultrakb.runtime.requests import ContinueConversation, RunPendingJob
from ultrakb.storage.database import StorageFormatError

logger = logging.getLogger(__name__)


def confirm_stops(root: Path, stops: Sequence[Any]) -> None:
    for request in stops:
        if request.generation is None:
            continue  # Old summaries without a generation cannot mutate an existing KB.
        try:
            with expected_generation(root, request.generation):
                scope = view_scope(root, request.view_id) if request.view_id is not None else None
                stop_pending_job(
                    root, request.job_id, request.dispatch_id, request.generation, scope=scope
                )
        except (KnowledgeBaseRemoved, StorageFormatError):
            pass  # A replaced or unsupported KB cannot accept the old delivery.


class PendingDispatcher:
    """GUI-free dispatcher that offers idle runtime slots to durable pending jobs."""

    def __init__(
        self,
        manager: Any,
        *,
        poll_interval: float = 1.0,
        chat_outbox: Any = None,
    ) -> None:
        self._manager_source = manager
        self.poll_interval = poll_interval
        self._chat_outbox_source = chat_outbox
        self.roots: list[Path] = []
        self._lock = threading.Lock()
        self._poll_lock = threading.Lock()
        self._chat_tasks: dict[Path, tuple[str, str, str]] = {}
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def manager(self) -> Any:
        return self._manager_source() if callable(self._manager_source) else self._manager_source

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _resolve_chat_outbox(self) -> Any:
        source = self._chat_outbox_source
        return source() if callable(source) else source

    def watch(self, root: Path) -> None:
        resolved = Path(root).expanduser().resolve()
        with self._lock:
            if resolved not in self.roots:
                self.roots.append(resolved)

    def unwatch(self, root: Path) -> None:
        resolved = Path(root).expanduser().resolve()
        with self._lock:
            self.roots = [item for item in self.roots if item != resolved]

    def _recover_outbox_if_idle(self, root: Path, manager: Any) -> str | None:
        outbox = self._resolve_chat_outbox()
        if outbox is None:
            return None

        def submit(request: ContinueConversation, generation: str) -> str:
            assert request.attempt_id and request.session_id
            task_id = manager.submit(root, [request], expected_kb_generation=generation)
            self._chat_tasks[root] = (task_id, request.attempt_id, request.session_id)
            return task_id

        try:
            if delivery := self._chat_tasks.get(root):
                task_id, submission_id, session_id = delivery
                try:
                    view = manager.get(task_id)
                except KeyError:
                    view = None
                result = view.results[0] if view is not None and view.results else None
                outbox.discard(root, submission_id)
                del self._chat_tasks[root]
                if manager.event_bus is not None:
                    manager.event_bus.publish(
                        RuntimeEventType.CHAT_FINAL,
                        kb_id=root.name,
                        session_id=session_id,
                        status=result.status if result else view.state if view else "interrupted",
                        message=result.error if result else view.error if view else None,
                        payload={"submission_id": submission_id},
                    )
            if outbox.has_pending(root) and not self._stop_event.is_set():
                return outbox.recover(root, submit=submit)
        except Exception as error:
            logger.warning("Pending dispatcher outbox recovery for %s: %s", root, error)
        return None

    def poll_once(self) -> str | None:
        """Claim and submit at most one pending job for an idle watched KB."""
        if not self._poll_lock.acquire(blocking=False):
            return None
        try:
            return self._poll_once()
        finally:
            self._poll_lock.release()

    def _poll_once(self) -> str | None:
        with self._lock:
            candidates = tuple(self.roots)
        if not candidates or self._stop_event.is_set():
            return None
        active_manager = self.manager
        for root in candidates:
            if self._stop_event.is_set() or active_manager.has_work(root):
                continue
            with self._lock:
                if root in self.roots:
                    self.roots.remove(root)
                    self.roots.append(root)
            if task_id := self._recover_outbox_if_idle(root, active_manager):
                return task_id
            try:
                selected = claim_pending_job(root, cancelled=self._stop_event.is_set)
            except Exception as error:
                logger.warning("Pending dispatcher: %s", error)
                return None
            if selected and not self._stop_event.is_set():
                return str(
                    active_manager.submit(
                        root,
                        [RunPendingJob(selected["id"], selected["dispatch_id"])],
                    )
                )
            return None
        return None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        outbox = self._resolve_chat_outbox()
        if outbox is not None:
            for root in outbox.pending_roots():
                self.watch(root)
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="ultrakb-pending-dispatcher",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _run(self) -> None:
        while not self._stop_event.wait(self.poll_interval):
            self.poll_once()


__all__ = ["PendingDispatcher", "confirm_stops"]
