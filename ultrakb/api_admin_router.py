"""Sidecar admin routes: batch removal preview, KB diagnosis/recovery, citation verify."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from ultrakb.api_helpers import require_bearer_token, resolve_kb
from ultrakb.api_models import DocumentSourceResponse
from ultrakb.api_views import resolve_api_scope
from ultrakb.application.answer_citations import (
    citation_targets,
    read_answer_reference,
    read_answer_reference_page,
)
from ultrakb.application.batch_removal import preview_batch_removal
from ultrakb.application.document_actions import DocumentIdentity
from ultrakb.application.kb_recovery import diagnose_kb, recover_kb
from ultrakb.config import resolve_kb_alias
from ultrakb.storage.database import StorageFormatError

admin_router = APIRouter(dependencies=[Depends(require_bearer_token)])


class BatchRemovePreviewRequest(BaseModel):
    kb: str = Field(..., min_length=1)
    source_ids: list[str] = Field(..., min_length=1)
    view_id: str | None = None
    keep_raw: bool = False
    keep_empty: bool = False


class KbTargetRequest(BaseModel):
    kb: str | None = None
    path: str | None = None


class KbRecoverRequest(KbTargetRequest):
    rebuild_wal_shm: bool = False
    run_repair: bool = True


class CitationExtractRequest(BaseModel):
    markdown: str = Field(..., min_length=1)


class CitationVerifyRequest(BaseModel):
    kb: str = Field(..., min_length=1)
    reference: dict[str, Any]
    historical_unknown: bool = False


class CitationPageRequest(BaseModel):
    kb: str = Field(..., min_length=1)
    reference: dict[str, Any]
    page: int = Field(ge=1)


def _resolve_admin_kb_dir(kb: str | None, path: str | None) -> Path:
    if path is not None and path.strip():
        candidate = Path(path).expanduser()
        if not candidate.is_absolute():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="KB path must be an absolute directory",
            )
        return candidate.resolve()
    if kb is not None and kb.strip():
        try:
            return resolve_kb_alias(kb)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Either 'kb' or absolute 'path' is required",
    )


@admin_router.post("/api/v1/admin/batch-remove/preview")
async def batch_remove_preview_endpoint(
    request: BatchRemovePreviewRequest,
) -> dict[str, Any]:
    kb_dir = await asyncio.to_thread(resolve_kb, request.kb)
    scope = await resolve_api_scope(kb_dir, request.view_id)
    identities = [DocumentIdentity("source", sid) for sid in request.source_ids]
    try:
        preview = await asyncio.to_thread(
            preview_batch_removal,
            kb_dir,
            identities,
            scope=scope,
            keep_raw=request.keep_raw,
            keep_empty=request.keep_empty,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Batch removal preview failed: {exc}",
        ) from exc
    data = asdict(preview)
    data["encoded_preview"] = preview.encode()
    return data


@admin_router.post("/api/v1/admin/kb/diagnose")
async def kb_diagnose_endpoint(request: KbTargetRequest) -> dict[str, Any]:
    kb_dir = await asyncio.to_thread(_resolve_admin_kb_dir, request.kb, request.path)
    return await asyncio.to_thread(diagnose_kb, kb_dir)


@admin_router.post("/api/v1/admin/kb/recover")
async def kb_recover_endpoint(request: KbRecoverRequest) -> dict[str, Any]:
    kb_dir = await asyncio.to_thread(_resolve_admin_kb_dir, request.kb, request.path)
    try:
        return await asyncio.to_thread(
            recover_kb,
            kb_dir,
            rebuild_wal_shm=request.rebuild_wal_shm,
            run_repair=request.run_repair,
        )
    except StorageFormatError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@admin_router.post("/api/v1/admin/citations/extract")
async def citations_extract_endpoint(request: CitationExtractRequest) -> dict[str, Any]:
    targets = citation_targets(request.markdown)
    return {
        "targets": [{"target": raw, "path": normalized} for raw, normalized in targets],
    }


def _serialize_reading_assets(assets: Any) -> dict[str, Any]:
    """Convert ``ReadingAssets`` (containing ``Path``/``MappingProxyType``/``bytes``) to JSON."""
    if isinstance(assets, dict):
        return assets
    images = getattr(assets, "images", None)
    image_keys = (
        sorted(str(key) for key in images.keys())
        if images is not None and hasattr(images, "keys")
        else []
    )
    return {
        "publication_id": getattr(assets, "publication_id", None),
        "page": getattr(assets, "page", None),
        "base_url": getattr(assets, "base_url", None),
        "images": image_keys,
    }


@admin_router.post("/api/v1/admin/citations/verify")
async def citations_verify_endpoint(request: CitationVerifyRequest) -> dict[str, Any]:
    kb_dir = await asyncio.to_thread(resolve_kb, request.kb)
    try:
        content, note, assets = await asyncio.to_thread(
            read_answer_reference,
            kb_dir,
            request.reference,
            historical_unknown=request.historical_unknown,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {
        "kb": request.kb,
        "content": content,
        "note": note,
        "assets": _serialize_reading_assets(assets),
    }


@admin_router.post("/api/v1/admin/citations/page", response_model=DocumentSourceResponse)
async def citation_page_endpoint(request: CitationPageRequest) -> DocumentSourceResponse:
    kb_dir = await asyncio.to_thread(resolve_kb, request.kb)
    try:
        page = await asyncio.to_thread(
            read_answer_reference_page, kb_dir, request.reference, request.page
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DocumentSourceResponse(**page)


__all__ = ["admin_router"]
