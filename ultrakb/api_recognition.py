"""Authenticated adapters for shared PDF recognition previews, reading and continuation."""

import asyncio
from dataclasses import asdict
from pathlib import Path
from threading import Event
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, SecretStr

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


class LocalOcrInstallRequest(BaseModel):
    wheelhouse: str | None = None


class LocalOcrImportRequest(BaseModel):
    package_path: str = Field(..., min_length=1)


class LocalOcrExportRequest(BaseModel):
    destination_path: str = Field(..., min_length=1)


class PaddleOcrTestRequest(BaseModel):
    kb: str | None = None
    endpoint: str | None = None
    api_key: SecretStr | None = None
    model: str | None = None
    timeout: float = Field(default=15.0, gt=0.0, le=60.0)


class VisionTestRequest(BaseModel):
    kb: str | None = None
    source: Literal["reuse_main", "dedicated"] = "reuse_main"
    model: str | None = None
    endpoint: str | None = None
    api_key: SecretStr | None = None


async def _optional_kb_root(kb: str | None) -> Path | None:
    if kb is None or not kb.strip():
        return None
    return await asyncio.to_thread(_resolve_kb, kb)


@recognition_router.get("/api/v1/recognition/local-ocr/status")
async def local_ocr_status_endpoint() -> dict[str, Any]:
    from ultrakb.application.recognition_setup import get_local_ocr_status

    return await asyncio.to_thread(get_local_ocr_status)


@recognition_router.post("/api/v1/recognition/local-ocr/install")
async def local_ocr_install_endpoint(
    request: LocalOcrInstallRequest | None = None,
) -> dict[str, Any]:
    from ultrakb.application.recognition_setup import install_local_ocr_package

    req = request or LocalOcrInstallRequest()
    stopped = Event()
    try:
        return await run_blocking(
            lambda: install_local_ocr_package(
                wheelhouse=req.wheelhouse,
                cancelled=stopped.is_set,
            ),
            on_cancel=stopped.set,
        )
    except (ValueError, FileExistsError, OSError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"本地 OCR 离线包安装失败：{exc}",
        ) from exc


@recognition_router.post("/api/v1/recognition/local-ocr/import")
async def local_ocr_import_endpoint(request: LocalOcrImportRequest) -> dict[str, Any]:
    from ultrakb.application.recognition_setup import import_local_ocr_package

    stopped = Event()
    try:
        return await run_blocking(
            lambda: import_local_ocr_package(
                request.package_path,
                cancelled=stopped.is_set,
            ),
            on_cancel=stopped.set,
        )
    except (ValueError, FileExistsError, OSError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"导入本地 OCR 离线包失败：{exc}",
        ) from exc


@recognition_router.post("/api/v1/recognition/local-ocr/export")
async def local_ocr_export_endpoint(request: LocalOcrExportRequest) -> dict[str, Any]:
    from ultrakb.application.recognition_setup import export_local_ocr_package

    stopped = Event()
    try:
        return await run_blocking(
            lambda: export_local_ocr_package(
                request.destination_path,
                cancelled=stopped.is_set,
            ),
            on_cancel=stopped.set,
        )
    except (ValueError, FileExistsError, OSError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"导出本地 OCR 离线包失败：{exc}",
        ) from exc


@recognition_router.post("/api/v1/recognition/ocr/test")
async def paddle_ocr_test_endpoint(request: PaddleOcrTestRequest) -> dict[str, Any]:
    from ultrakb.application.recognition_setup import test_paddle_ocr_connection

    kb_dir = await _optional_kb_root(request.kb)
    raw_key = request.api_key.get_secret_value() if request.api_key is not None else None
    try:
        return await asyncio.to_thread(
            test_paddle_ocr_connection,
            kb_dir=kb_dir,
            endpoint=request.endpoint,
            api_key=raw_key,
            model=request.model,
            timeout=request.timeout,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@recognition_router.post("/api/v1/recognition/vision/test")
async def vision_test_endpoint(request: VisionTestRequest) -> dict[str, Any]:
    from ultrakb.application.recognition_setup import test_and_verify_vision_connection

    kb_dir = await _optional_kb_root(request.kb)
    raw_key = request.api_key.get_secret_value() if request.api_key is not None else None
    stopped = Event()
    try:
        return await run_blocking(
            lambda: test_and_verify_vision_connection(
                kb_dir=kb_dir,
                source=request.source,
                model=request.model,
                endpoint=request.endpoint,
                api_key=raw_key,
                cancelled=stopped.is_set,
            ),
            on_cancel=stopped.set,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
