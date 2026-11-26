"""Open or delete a local knowledge base through its shared lifecycle operations."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from starlette.concurrency import run_in_threadpool

from ultrakb.api_helpers import _is_kb_dir, require_bearer_token, resolve_kb
from ultrakb.api_models import KbDeleteRequest, KbDeleteResponse, KbOpenRequest, KbOpenResponse
from ultrakb.application.knowledge_bases import open_workspace
from ultrakb.config import registered_kbs
from ultrakb.kb_admin import delete_kb, resolve_deletion_alias
from ultrakb.mutation import RecoveryRequired
from ultrakb.storage.database import SCHEMA_VERSION, StorageFormatError

kbs_router = APIRouter()


@kbs_router.post("/api/v1/kb/open", response_model=KbOpenResponse)
async def open_kb_endpoint(
    request: KbOpenRequest,
    _: None = Depends(require_bearer_token),
) -> KbOpenResponse:
    kb_dir = await asyncio.to_thread(resolve_kb, request.kb)
    if request.expected_path is not None and Path(request.expected_path) != kb_dir:
        raise HTTPException(status_code=409, detail="知识库位置已变化，请重新选择后打开。")
    try:
        upgraded_from = await run_in_threadpool(
            open_workspace,
            kb_dir,
            expected=request.expected_storage_identity,
            require_identity="expected_storage_identity" in request.model_fields_set,
        )
    except (StorageFormatError, OSError, RecoveryRequired) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return KbOpenResponse(kb=request.kb, schema_version=SCHEMA_VERSION, upgraded_from=upgraded_from)


@kbs_router.post("/api/v1/kb/delete", response_model=KbDeleteResponse)
async def delete_kb_endpoint(
    request: KbDeleteRequest,
    _: None = Depends(require_bearer_token),
) -> KbDeleteResponse:
    # Type-the-name confirmation, re-checked server-side: this physically
    # removes the whole KB directory (raw docs + wiki) and is irreversible, so
    # it must never fire from a client that skipped the guard.
    if request.confirm_name != request.kb:
        raise HTTPException(status_code=400, detail="confirm_name does not match the KB name.")
    try:
        kb_dir = await asyncio.to_thread(resolve_deletion_alias, request.kb)
    except ValueError as exc:  # malformed name
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # Accept a live KB dir OR a registered name whose directory is already gone
    # (a ghost entry) — delete_kb cleans up both; reject anything else with 404.
    registered = any(p == kb_dir for _, p in (await asyncio.to_thread(registered_kbs)))
    if not _is_kb_dir(kb_dir) and not registered:
        raise HTTPException(status_code=404, detail=f"No knowledge base named {request.kb!r}.")
    try:
        await run_in_threadpool(delete_kb, kb_dir)
    except ValueError as exc:  # resolved to an existing path that is not a KB
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError:
        pass  # a concurrent delete already removed it — idempotent success
    except OSError as exc:  # rmtree failed (permission/disk; a still-open file on Windows)
        raise HTTPException(
            status_code=500, detail=f"Failed to delete the knowledge base: {exc}"
        ) from exc
    return KbDeleteResponse(deleted=True, kb=request.kb, path=str(kb_dir))
