"""Ingest, listing, lint, remove, recompile, deck, and skill REST endpoints."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from ultrakb.api_helpers import (
    _iter_deck,
    _iter_skill,
    _parse_stream_form,
    _reserve_add_uploads,
    _run_add_uploads,
    _stream_add_uploads,
    _stream_deck,
    _stream_recompile,
    _stream_remove,
    _stream_skill,
    _write_add_uploads,
    require_bearer_token,
)
from ultrakb.api_models import (
    AddResponse,
    DeckRequest,
    DeckResponse,
    KbRequest,
    LintRequest,
    LintResponse,
    ListResponse,
    RecompileRequest,
    RecompileResponse,
    RemoveRequest,
    RemoveResponse,
    SkillRequest,
    SkillResponse,
    StatusResponse,
)
from ultrakb.api_views import resolve_api_read_scope, resolve_api_scope
from ultrakb.application.knowledge_bases import get_kb_list, get_kb_status


def _resolve_kb(kb: str):
    import ultrakb.api as api_module

    return api_module._resolve_kb(kb)


def build_ingest_router(kb_mutation_lock: Callable[[str], asyncio.Lock]) -> APIRouter:
    """Create the ingest/maintenance router bound to an app's per-KB mutation lock."""
    router = APIRouter()

    @router.post("/api/v1/add", response_model=AddResponse)
    async def add_endpoint(
        kb: str = Form(...),
        stream: str = Form("true"),
        files: list[UploadFile] = File(default=[]),
        download_remote_assets: bool | None = Form(None),
        _: None = Depends(require_bearer_token),
    ) -> Any:
        resolved_kb_dir = await asyncio.to_thread(_resolve_kb, kb)
        if not files:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No files uploaded.",
            )
        reserved = await run_in_threadpool(_reserve_add_uploads, resolved_kb_dir, files)
        saved_uploads = await _write_add_uploads(reserved, files)
        if _parse_stream_form(stream):
            from ultrakb.api_uploads import UploadStreamingResponse

            return UploadStreamingResponse(
                _stream_add_uploads(
                    kb,
                    resolved_kb_dir,
                    saved_uploads,
                    download_remote_assets=download_remote_assets,
                ),
                uploads=saved_uploads,
                media_type="text/event-stream",
            )
        return await _run_add_uploads(
            kb,
            resolved_kb_dir,
            saved_uploads,
            download_remote_assets=download_remote_assets,
        )

    @router.post("/api/v1/list", response_model=ListResponse)
    async def list_endpoint(
        request: KbRequest,
        _: None = Depends(require_bearer_token),
    ) -> ListResponse:
        kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
        scope = await resolve_api_read_scope(kb_dir, request.view_id, request.publication_id)
        try:
            return ListResponse(**await run_in_threadpool(get_kb_list, kb_dir, scope=scope))
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"List failed: {exc}",
            ) from exc

    @router.post("/api/v1/status", response_model=StatusResponse)
    async def status_endpoint(
        request: KbRequest,
        _: None = Depends(require_bearer_token),
    ) -> StatusResponse:
        kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
        scope = await resolve_api_read_scope(kb_dir, request.view_id, request.publication_id)
        try:
            return StatusResponse(**await run_in_threadpool(get_kb_status, kb_dir, scope=scope))
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Status failed: {exc}",
            ) from exc

    @router.post("/api/v1/lint", response_model=LintResponse)
    async def lint_endpoint(
        request: LintRequest,
        _: None = Depends(require_bearer_token),
    ) -> LintResponse:
        import ultrakb.api as api_module

        kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
        try:
            if request.fix:
                async with kb_mutation_lock(request.kb):
                    return LintResponse(
                        **await api_module.run_lint_report(
                            kb_dir,
                            fix=True,
                            scope=await resolve_api_scope(kb_dir, request.view_id),
                        )
                    )
            return LintResponse(
                **await api_module.run_lint_report(
                    kb_dir,
                    fix=False,
                    scope=await resolve_api_scope(kb_dir, request.view_id),
                )
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Lint failed: {exc}",
            ) from exc

    @router.post("/api/v1/remove", response_model=RemoveResponse)
    async def remove_endpoint(
        request: RemoveRequest,
        _: None = Depends(require_bearer_token),
    ) -> Any:
        import ultrakb.api as api_module

        kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
        if request.stream:
            return StreamingResponse(
                _stream_remove(request, kb_dir),
                media_type="text/event-stream",
            )
        result = await run_in_threadpool(
            api_module.run_remove_for_api,
            kb_dir,
            request.identifier,
            keep_raw=request.keep_raw,
            keep_empty=request.keep_empty,
            dry_run=request.dry_run,
            scope=await resolve_api_scope(kb_dir, request.view_id),
            version=request.version,
        )
        status_value = result.get("status")
        if status_value == "not_found":
            raise HTTPException(
                status_code=404, detail=result.get("message", "Document not found.")
            )
        if status_value == "multiple":
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Identifier matches multiple documents.",
                    "candidates": result.get("candidates", []),
                },
            )
        return RemoveResponse(**result)

    @router.post("/api/v1/recompile", response_model=RecompileResponse)
    async def recompile_endpoint(
        request: RecompileRequest,
        fastapi_request: Request,
        _: None = Depends(require_bearer_token),
    ) -> Any:
        import ultrakb.api as api_module

        kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
        if request.stream:
            lock = kb_mutation_lock(request.kb)
            return StreamingResponse(
                _stream_recompile(request, kb_dir, lock, fastapi_request),
                media_type="text/event-stream",
            )
        targets: list[dict[str, Any]] | None = None
        candidates: list[dict[str, str]] | None = None
        error_code: int | None = None
        error_message: str | None = None
        result: dict[str, Any] = {}
        async with kb_mutation_lock(request.kb):
            async for event in api_module.iter_recompile(
                kb_dir,
                request.doc_name,
                unit_id=request.unit_id,
                all_docs=request.all_docs,
                dry_run=request.dry_run,
                scope=await resolve_api_scope(kb_dir, request.view_id),
                refresh_schema=request.refresh_schema,
            ):
                name = event.get("event")
                if name == "plan":
                    targets = event.get("targets", [])
                elif name == "error":
                    error_code = event.get("code", 500)
                    error_message = event.get("message", "Recompile failed.")
                    candidates = event.get("candidates")
                elif name == "final":
                    result = event
        if error_code is not None:
            if error_code == 409 and candidates is not None:
                raise HTTPException(
                    status_code=409,
                    detail={"message": error_message, "candidates": candidates},
                )
            raise HTTPException(status_code=error_code, detail=error_message)
        return RecompileResponse(
            status=result.get("status", "done"),
            total=result.get("total", 0),
            recompiled=result.get("recompiled", 0),
            skipped=result.get("skipped", 0),
            blocked=result.get("blocked", 0),
            partial=result.get("partial", 0),
            docs=result.get("docs", []),
            targets=targets,
            candidates=candidates,
        )

    @router.post("/api/v1/deck", response_model=DeckResponse)
    async def deck_endpoint(
        request: DeckRequest,
        fastapi_request: Request,
        _: None = Depends(require_bearer_token),
    ) -> Any:
        kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
        if request.stream:
            lock = kb_mutation_lock(request.kb)
            return StreamingResponse(
                _stream_deck(request, kb_dir, lock, fastapi_request),
                media_type="text/event-stream",
            )
        from ultrakb.api_generators import collect_generation_response

        async with kb_mutation_lock(request.kb):
            return await collect_generation_response(_iter_deck(request, kb_dir), DeckResponse)

    @router.post("/api/v1/skill", response_model=SkillResponse)
    async def skill_endpoint(
        request: SkillRequest,
        fastapi_request: Request,
        _: None = Depends(require_bearer_token),
    ) -> Any:
        kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
        if request.stream:
            lock = kb_mutation_lock(request.kb)
            return StreamingResponse(
                _stream_skill(request, kb_dir, lock, fastapi_request),
                media_type="text/event-stream",
            )
        from ultrakb.api_generators import collect_generation_response

        async with kb_mutation_lock(request.kb):
            return await collect_generation_response(_iter_skill(request, kb_dir), SkillResponse)

    return router


__all__ = ["build_ingest_router"]
