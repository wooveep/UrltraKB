"""Sidecar runtime task orchestration, diagnostics, SSE events, and shutdown routes."""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ultrakb.api_helpers import require_bearer_token, resolve_kb
from ultrakb.application.diagnostics import (
    plan_source_page_retry,
)
from ultrakb.application.diagnostics import (
    read_source_diagnostics as _read_source_diagnostics,
)
from ultrakb.inputs import SUPPORTED_EXTENSIONS
from ultrakb.runtime.event_bus import RuntimeEventBus
from ultrakb.runtime.events import RuntimeEventType
from ultrakb.runtime.pending_control import PendingDispatcher
from ultrakb.runtime.requests import (
    ImportFile,
    ImportUrl,
    RefreshKnowledge,
    RetrySource,
    UnitRequest,
)
from ultrakb.runtime.task_actions import preview_retry, retry_task
from ultrakb.runtime.task_status import serialize_task_view
from ultrakb.runtime.tasks import TaskManager


class ImportLocalRequest(BaseModel):
    kb: str = Field(..., min_length=1)
    paths: list[str] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)
    recursive: bool = True
    view_id: str | None = None
    download_remote_assets: bool | None = None
    recognition_permission: Literal["allowed", "deferred"] = "allowed"
    validation_mode: Literal["lenient", "strict"] | None = None


class RetryTaskRequest(BaseModel):
    indices: list[int] | None = None


class RetrySourcePagesRequest(BaseModel):
    kb: str = Field(..., min_length=1)
    page_paths: list[str] | None = None
    unit_revision_id: str | None = None
    view_id: str | None = None
    retry_failed_response: bool = False
    full_source: bool = False


class ShutdownRequest(BaseModel):
    mode: Literal["wait", "stop"] = "wait"


def _expand_local_paths(
    raw_paths: list[str], *, recursive: bool
) -> tuple[list[Path], list[dict[str, str]]]:
    accepted: list[Path] = []
    skipped: list[dict[str, str]] = []
    seen: set[Path] = set()
    for raw in raw_paths:
        if not raw or not raw.strip():
            continue
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            skipped.append({"path": raw, "reason": "must be an absolute path"})
        elif not candidate.exists():
            skipped.append({"path": raw, "reason": "path does not exist"})
        elif candidate.is_file():
            resolved = candidate.resolve()
            if resolved.suffix.lower() not in SUPPORTED_EXTENSIONS:
                skipped.append({"path": str(resolved), "reason": "unsupported extension"})
            elif resolved not in seen:
                seen.add(resolved)
                accepted.append(resolved)
        elif candidate.is_dir():
            root = candidate.resolve()
            for item in sorted(root.rglob("*") if recursive else root.glob("*")):
                if not item.is_file() or item.is_symlink():
                    continue
                resolved = item.resolve()
                if not resolved.is_relative_to(root):
                    skipped.append({"path": str(item), "reason": "symlink escapes directory"})
                elif resolved.suffix.lower() in SUPPORTED_EXTENSIONS and resolved not in seen:
                    seen.add(resolved)
                    accepted.append(resolved)
        else:
            skipped.append({"path": raw, "reason": "unsupported filesystem entry"})
    return accepted, skipped


def build_runtime_router(
    get_task_manager: Callable[[], TaskManager],
    event_bus: RuntimeEventBus,
    *,
    pending_dispatcher: PendingDispatcher | None = None,
    shutdown_callback: Callable[[str], None] | None = None,
) -> APIRouter:
    """Create the Sidecar runtime router."""
    router = APIRouter()

    @router.get("/api/v1/health")
    async def health_endpoint() -> dict[str, Any]:
        from ultrakb import __version__

        return {
            "status": "ok",
            "version": __version__,
            "pid": os.getpid(),
            "latest_event_seq": event_bus.latest_seq,
        }

    @router.post("/api/v1/runtime/tasks/import-local")
    async def import_local_endpoint(
        request: ImportLocalRequest, _: None = Depends(require_bearer_token)
    ) -> dict[str, Any]:
        kb_dir = await asyncio.to_thread(resolve_kb, request.kb)
        files, skipped = await asyncio.to_thread(
            _expand_local_paths, request.paths, recursive=request.recursive
        )
        units: list[UnitRequest] = []
        try:
            for file_path in files:
                units.append(
                    ImportFile(
                        source=str(file_path),
                        view_id=request.view_id,
                        download_remote_assets=request.download_remote_assets,
                        recognition_permission=request.recognition_permission,
                    )
                )
            for url in request.urls:
                if url and url.strip():
                    units.append(ImportUrl(url=url.strip(), view_id=request.view_id))
        except ValueError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
        if not units:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "No valid local files or URLs to import."
            )
        manager = get_task_manager()
        if pending_dispatcher is not None:
            pending_dispatcher.watch(kb_dir)
        try:
            task_id = await asyncio.to_thread(
                manager.submit,
                kb_dir,
                units,
                validation_mode=request.validation_mode,
            )
            view = await asyncio.to_thread(manager.get, task_id)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
        return {
            "task_id": task_id,
            "kb": request.kb,
            "kb_dir": str(kb_dir),
            "validation_mode": request.validation_mode,
            "submitted_count": len(units),
            "skipped_paths": skipped,
            "task": serialize_task_view(view),
        }

    @router.get("/api/v1/runtime/tasks")
    async def list_runtime_tasks_endpoint(
        kb: str | None = Query(default=None),
        state: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
        _: None = Depends(require_bearer_token),
    ) -> dict[str, Any]:
        kb_filter = str(await asyncio.to_thread(resolve_kb, kb)) if kb is not None else None
        views = list(await asyncio.to_thread(get_task_manager().tasks))
        if kb_filter is not None:
            views = [v for v in views if v.kb_dir == kb_filter]
        if state is not None:
            views = [v for v in views if v.state == state]
        views = list(reversed(views))[:limit]
        return {"tasks": [serialize_task_view(v) for v in views], "total": len(views)}

    @router.get("/api/v1/runtime/tasks/{task_id}")
    async def get_runtime_task_endpoint(
        task_id: str, _: None = Depends(require_bearer_token)
    ) -> dict[str, Any]:
        try:
            return serialize_task_view(await asyncio.to_thread(get_task_manager().get, task_id))
        except KeyError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Task not found: {task_id}") from exc

    @router.post("/api/v1/runtime/tasks/{task_id}/stop")
    async def stop_runtime_task_endpoint(
        task_id: str, _: None = Depends(require_bearer_token)
    ) -> dict[str, Any]:
        manager = get_task_manager()
        try:
            await asyncio.to_thread(manager.stop, task_id)
            return serialize_task_view(await asyncio.to_thread(manager.get, task_id))
        except KeyError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Task not found: {task_id}") from exc

    @router.post("/api/v1/runtime/tasks/{task_id}/retry")
    async def retry_runtime_task_endpoint(
        task_id: str,
        request: RetryTaskRequest | None = None,
        _: None = Depends(require_bearer_token),
    ) -> dict[str, Any]:
        manager = get_task_manager()
        try:
            preview = await asyncio.to_thread(preview_retry, manager, task_id)
            if not preview.allowed:
                raise HTTPException(
                    status.HTTP_409_CONFLICT, preview.reason or "Task cannot be retried"
                )
            if request and request.indices is not None:
                selected = tuple(sorted(set(request.indices)))
                invalid = set(selected) - set(preview.indices)
                if not selected or invalid:
                    raise HTTPException(
                        status.HTTP_400_BAD_REQUEST, f"Invalid retry indices: {sorted(invalid)}"
                    )
                _view, requests, _ids = await asyncio.to_thread(manager.retry_inputs, task_id)
                new_task_id = await asyncio.to_thread(
                    manager.submit,
                    Path(preview.kb_dir),
                    [requests[i] for i in selected],
                    retry_of=task_id,
                )
            else:
                new_task_id = await asyncio.to_thread(retry_task, manager, preview)
            view = await asyncio.to_thread(manager.get, new_task_id)
        except KeyError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Task not found: {task_id}") from exc
        except ValueError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        return {
            "task_id": new_task_id,
            "retry_of": task_id,
            "task": serialize_task_view(view),
        }

    @router.post("/api/v1/runtime/sources/{source_id}/retry-pages")
    async def retry_source_pages_endpoint(
        source_id: str,
        request: RetrySourcePagesRequest,
        _: None = Depends(require_bearer_token),
    ) -> dict[str, Any]:
        kb_dir = await asyncio.to_thread(resolve_kb, request.kb)
        try:
            plan = await asyncio.to_thread(
                plan_source_page_retry,
                kb_dir,
                source_id,
                page_paths=request.page_paths,
                full_source=request.full_source,
                unit_revision_id=request.unit_revision_id,
            )
            if plan.mode == "refresh_pages":
                unit: UnitRequest = RefreshKnowledge(
                    source_ids=(source_id,), page_paths=plan.page_paths, view_id=request.view_id
                )
            else:
                unit = RetrySource(
                    source_id=source_id,
                    view_id=request.view_id,
                    retry_failed_response=request.retry_failed_response,
                    deferred_page_paths=plan.page_paths,
                    source_revision_id=plan.source_revision_id,
                    deferred_unit_revisions=plan.deferred_unit_revisions,
                )
        except ValueError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
        manager = get_task_manager()
        if pending_dispatcher is not None:
            pending_dispatcher.watch(kb_dir)
        try:
            task_id = await asyncio.to_thread(manager.submit, kb_dir, [unit])
            view = await asyncio.to_thread(manager.get, task_id)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
        return {
            "task_id": task_id,
            "source_id": source_id,
            "kb": request.kb,
            "mode": plan.mode,
            "page_paths": list(plan.page_paths),
            "deferred_matched": plan.deferred_matched,
            "task": serialize_task_view(view),
        }

    @router.get("/api/v1/runtime/sources/{source_id}/diagnostics")
    async def source_diagnostics_endpoint(
        source_id: str,
        kb: str = Query(..., min_length=1),
        _: None = Depends(require_bearer_token),
    ) -> dict[str, Any]:
        kb_dir = await asyncio.to_thread(resolve_kb, kb)
        return {"kb": kb, **(await asyncio.to_thread(_read_source_diagnostics, kb_dir, source_id))}

    @router.get("/api/v1/runtime/events")
    async def runtime_events_endpoint(
        request: Request,
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
        since: int | None = Query(default=None, ge=0),
        kb_id: str | None = Query(default=None),
        task_id: str | None = Query(default=None),
        max_events: int | None = Query(default=None, ge=1),
        timeout_seconds: float | None = Query(default=None, ge=0.0),
        _: None = Depends(require_bearer_token),
    ) -> StreamingResponse:
        resume_id: int | str | None = last_event_id if last_event_id is not None else since

        async def _stream() -> AsyncIterator[str]:
            sent = 0
            deadline = time.monotonic() + timeout_seconds if timeout_seconds is not None else None
            heartbeat = 0.25 if deadline is not None else 15.0
            stream = event_bus.subscribe(
                resume_id, kb_id=kb_id, task_id=task_id, heartbeat_seconds=heartbeat
            )
            async with aclosing(stream):
                async for event in stream:
                    if await request.is_disconnected():
                        break
                    if event is None:
                        if deadline is not None and time.monotonic() >= deadline:
                            break
                        yield ": heartbeat\n\n"
                        continue
                    yield event.to_sse_payload()
                    sent += 1
                    if (max_events is not None and sent >= max_events) or (
                        deadline is not None and time.monotonic() >= deadline
                    ):
                        break

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("/api/v1/runtime/shutdown")
    async def runtime_shutdown_endpoint(
        request: ShutdownRequest | None = None, _: None = Depends(require_bearer_token)
    ) -> dict[str, Any]:
        mode = request.mode if request is not None else "wait"
        event_bus.publish(
            RuntimeEventType.LOG_ENTRY,
            level="info",
            message=f"Sidecar shutdown requested (mode={mode})",
            payload={"mode": mode},
        )
        if pending_dispatcher is not None:
            await asyncio.to_thread(pending_dispatcher.stop)
        await asyncio.to_thread(get_task_manager().shutdown, stop=(mode == "stop"))
        if shutdown_callback is not None:
            shutdown_callback(mode)
        return {"status": "shutting_down", "mode": mode}

    return router


__all__ = ["_read_source_diagnostics", "build_runtime_router"]
