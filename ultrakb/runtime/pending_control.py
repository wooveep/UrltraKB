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
from ultrakb.runtime.requests import RunPendingJob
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

    def _recover_outbox_if_idle(self, root: Path) -> None:
        outbox = self._resolve_chat_outbox()
        if outbox is None:
            return
        try:
            if hasattr(outbox, "has_pending") and not outbox.has_pending(root):
                return
            outbox.recover(root)
        except Exception as error:
            logger.warning("Pending dispatcher outbox recovery for %s: %s", root, error)

    def poll_once(self) -> str | None:
        """Claim and submit at most one pending job for an idle watched KB."""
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
            self._recover_outbox_if_idle(root)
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
