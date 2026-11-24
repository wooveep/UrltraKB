"""Watch lifecycle and watch SSE endpoints."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from ultrakb.api_helpers import _stream_watch_events, require_bearer_token
from ultrakb.api_models import KbRequest, WatchStartRequest, WatchStatusResponse
from ultrakb.watch_service import WatchRegistry


def _resolve_kb(kb: str):
    import ultrakb.api as api_module

    return api_module._resolve_kb(kb)


def build_watch_router(registry: WatchRegistry) -> APIRouter:
    """Create the watch router bound to an app's :class:`WatchRegistry`."""
    router = APIRouter()

    @router.post("/api/v1/watch/start", response_model=WatchStatusResponse)
    async def watch_start_endpoint(
        request: WatchStartRequest,
        _: None = Depends(require_bearer_token),
    ) -> WatchStatusResponse:
        kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
        try:
            await asyncio.to_thread(registry.start, request.kb, kb_dir, debounce=request.debounce)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Watch start failed: {exc}",
            ) from exc
        return WatchStatusResponse(**(await asyncio.to_thread(registry.status, request.kb)))

    @router.post("/api/v1/watch/stop", response_model=WatchStatusResponse)
    async def watch_stop_endpoint(
        request: KbRequest,
        _: None = Depends(require_bearer_token),
    ) -> WatchStatusResponse:
        await asyncio.to_thread(_resolve_kb, request.kb)
        if not (await asyncio.to_thread(registry.stop, request.kb)):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No active watcher for KB: {request.kb}",
            )
        return WatchStatusResponse(**(await asyncio.to_thread(registry.status, request.kb)))

    @router.post("/api/v1/watch/status", response_model=WatchStatusResponse)
    async def watch_status_endpoint(
        request: KbRequest,
        _: None = Depends(require_bearer_token),
    ) -> WatchStatusResponse:
        await asyncio.to_thread(_resolve_kb, request.kb)
        return WatchStatusResponse(**(await asyncio.to_thread(registry.status, request.kb)))

    @router.get("/api/v1/watch/events")
    async def watch_events_endpoint(
        request: Request,
        kb: str = Query(..., min_length=1),
        max_events: int | None = Query(default=None, ge=1),
        timeout_seconds: float | None = Query(default=None, ge=0),
        _: None = Depends(require_bearer_token),
    ) -> Any:
        await asyncio.to_thread(_resolve_kb, kb)
        return StreamingResponse(
            _stream_watch_events(registry, kb, max_events, timeout_seconds, request),
            media_type="text/event-stream",
        )

    return router


__all__ = ["build_watch_router"]
