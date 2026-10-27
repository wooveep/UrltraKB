"""Authenticated adapters for shared PDF recognition previews, reading and continuation."""

import asyncio
from dataclasses import asdict
from threading import Event

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ConfigDict

from ultrakb.api_helpers import _resolve_kb, require_bearer_token
from ultrakb.api_views import ViewRequest, resolve_api_scope
from ultrakb.application.execution import ExecutionContext
from ultrakb.application.recognition_actions import Action, RecognitionPreview
from ultrakb.context.workers import run_blocking
from ultrakb.source_records import RecordId

recognition_router = APIRouter(dependencies=[Depends(require_bearer_token)])


class PreviewRequest(ViewRequest):
    model_config = ConfigDict(extra="forbid")
    kb: str = "default"
    source_id: RecordId
    action: Action = "continue_gaps"
    request_id: RecordId | None = None


class ContinueRequest(ViewRequest):
    model_config = ConfigDict(extra="forbid")
    kb: str = "default"
    preview: RecognitionPreview


async def _invoke(kb, view_id, operation):
    stopped = Event()
    try:
        root = await asyncio.to_thread(_resolve_kb, kb)
        scope = await resolve_api_scope(root, view_id)
        return await run_blocking(
            lambda: operation(root, scope, ExecutionContext(cancelled=stopped.is_set)),
            on_cancel=stopped.set,
        )
    except KeyError as exc:
        raise HTTPException(404, "Unknown recognition record") from exc
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(409, "Recognition is busy, unavailable or the preview changed") from exc


@recognition_router.post("/api/v1/recognition/preview")
async def preview(request: PreviewRequest):
    from ultrakb.application.recognition_actions import preview_recognition

    return await _invoke(
        request.kb,
        request.view_id,
        lambda root, scope, context: preview_recognition(
            root,
            request.source_id,
            action=request.action,
            request_id=request.request_id,
            scope=scope,
        ),
    )


@recognition_router.post("/api/v1/recognition/continue")
async def proceed(request: ContinueRequest):
    from ultrakb.application.recognition_actions import continue_recognition

    return await _invoke(
        request.kb,
        request.view_id,
        lambda root, scope, context: asdict(
            continue_recognition(root, request.preview, context=context, scope=scope)
        ),
    )


@recognition_router.get("/api/v1/recognition/{request_id}")
async def read(
    request_id: RecordId,
    kb: str = "default",
    view_id: str | None = None,
    diagnostics: bool = False,
):
    from ultrakb.application.recognition_diagnostics import recognition_diagnostics
    from ultrakb.application.recognition_reading import recognition_status

    operation = recognition_diagnostics if diagnostics else recognition_status
    return await _invoke(
        kb, view_id, lambda root, scope, context: operation(root, request_id, scope=scope)
    )
