"""FastAPI routes for Studio DOCX template management and document generation."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from ultrakb.api_helpers import require_bearer_token, resolve_kb
from ultrakb.application.docx_generation import generate_docx_document
from ultrakb.application.docx_templates import delete_template, save_uploaded_template
from ultrakb.context.workers import settle_tasks
from ultrakb.docx_studio import (
    list_documents,
    list_templates,
    read_document_bytes,
    read_document_meta,
)
from ultrakb.docx_studio.documents import DocumentVersionChanged
from ultrakb.docx_studio.generator import InvalidDocxResponse
from ultrakb.docx_studio.templates import MAX_TEMPLATE_BYTES
from ultrakb.lifecycle import KnowledgeBaseRemoved, read_lifecycle
from ultrakb.mutation import RecoveryRequired
from ultrakb.storage.database import DatabaseIdentity, StorageFormatError, open_database

docx_router = APIRouter()

_DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class DocxGenerateRequest(BaseModel):
    kb: str
    name: str
    intent: str
    template_id: str | None = None
    replace: bool = False


def _slugify_template_id(raw: str) -> str:
    base = re.sub(r"\.docx$", "", raw.strip(), flags=re.IGNORECASE)
    ascii_part = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")
    if len(ascii_part) >= 2 and ascii_part[0].isalnum():
        return ascii_part[:48]
    import hashlib

    return f"tpl-{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:8]}"


def _resolve_write_target(kb: str) -> tuple[Path, DatabaseIdentity]:
    root = resolve_kb(kb)
    with read_lifecycle(root), open_database(root, read_only=True) as db:
        return root, db.identity


async def _disconnect(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def _generate_while_connected(
    http_request: Request, request: DocxGenerateRequest, root: Path, expected: DatabaseIdentity
) -> dict[str, Any]:
    if await http_request.is_disconnected():
        raise HTTPException(status_code=499, detail="请求已断开，文档生成已取消。")
    disconnected = asyncio.create_task(_disconnect(http_request))
    worker = asyncio.create_task(
        generate_docx_document(
            root,
            name=request.name,
            intent=request.intent,
            template_id=request.template_id,
            replace=request.replace,
            expected=expected,
        )
    )
    try:
        done, _ = await asyncio.wait({worker, disconnected}, return_when=asyncio.FIRST_COMPLETED)
        if disconnected in done:
            disconnected.result()
            raise HTTPException(status_code=499, detail="请求已断开，文档生成已取消。")
        return worker.result()
    finally:
        for task in (worker, disconnected):
            if not task.done():
                task.cancel()
        if await settle_tasks(worker, disconnected):
            raise asyncio.CancelledError


@docx_router.get("/api/v1/docx/templates")
async def docx_list_templates_endpoint(
    kb: str = Query(...),
    _: None = Depends(require_bearer_token),
) -> dict[str, Any]:
    kb_dir = await asyncio.to_thread(resolve_kb, kb)
    items = await asyncio.to_thread(list_templates, kb_dir)
    return {"templates": items}


@docx_router.post("/api/v1/docx/templates")
async def docx_upload_template_endpoint(
    kb: str = Form(...),
    name: str = Form(""),
    template_id: str = Form(""),
    file: UploadFile = File(...),
    _: None = Depends(require_bearer_token),
) -> dict[str, Any]:
    filename = file.filename or "template.docx"
    if not filename.lower().endswith(".docx"):
        raise HTTPException(status_code=400, detail="仅支持上传 .docx 格式的 Word 文档模板")
    chosen_id = template_id.strip() or _slugify_template_id(name or filename)
    display_name = name.strip() or re.sub(r"\.docx$", "", filename, flags=re.IGNORECASE)
    try:
        kb_dir, expected = await asyncio.to_thread(_resolve_write_target, kb)
        if file.size is not None and file.size > MAX_TEMPLATE_BYTES:
            raise HTTPException(status_code=413, detail="模板文件超过 20 MB 限制")
        raw_bytes = await file.read(MAX_TEMPLATE_BYTES + 1)
        if len(raw_bytes) > MAX_TEMPLATE_BYTES:
            raise HTTPException(status_code=413, detail="模板文件超过 20 MB 限制")
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="上传的模板文件为空")
        meta = await asyncio.to_thread(
            save_uploaded_template,
            kb_dir,
            expected,
            template_id=chosen_id,
            display_name=display_name,
            filename=filename,
            docx_bytes=raw_bytes,
        )
    except (StorageFormatError, KnowledgeBaseRemoved, RecoveryRequired, FileExistsError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"template": meta}


@docx_router.delete("/api/v1/docx/templates/{template_id}")
async def docx_delete_template_endpoint(
    template_id: str,
    kb: str = Query(...),
    _: None = Depends(require_bearer_token),
) -> dict[str, Any]:
    try:
        kb_dir, expected = await asyncio.to_thread(_resolve_write_target, kb)
        await asyncio.to_thread(delete_template, kb_dir, expected, template_id)
    except (StorageFormatError, KnowledgeBaseRemoved, RecoveryRequired, FileExistsError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"模板不存在：{template_id}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"deleted": True, "id": template_id}


@docx_router.get("/api/v1/docx/documents")
async def docx_list_documents_endpoint(
    kb: str = Query(...),
    _: None = Depends(require_bearer_token),
) -> dict[str, Any]:
    kb_dir = await asyncio.to_thread(resolve_kb, kb)
    docs = await asyncio.to_thread(list_documents, kb_dir)
    return {"documents": docs}


@docx_router.post("/api/v1/docx/generate")
async def docx_generate_endpoint(
    request: DocxGenerateRequest,
    http_request: Request,
    _: None = Depends(require_bearer_token),
) -> dict[str, Any]:
    try:
        kb_dir, expected = await asyncio.to_thread(_resolve_write_target, request.kb)
        meta = await _generate_while_connected(http_request, request, kb_dir, expected)
    except (StorageFormatError, KnowledgeBaseRemoved, RecoveryRequired, FileExistsError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidDocxResponse as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        code = 429 if "RateLimitError" in str(exc) else 500
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    return {"status": "done", "document": meta}


@docx_router.get("/api/v1/docx/documents/{name}/preview")
async def docx_preview_endpoint(
    name: str,
    kb: str = Query(...),
    _: None = Depends(require_bearer_token),
) -> dict[str, Any]:
    kb_dir = await asyncio.to_thread(resolve_kb, kb)
    try:
        meta = await asyncio.to_thread(read_document_meta, kb_dir, name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return meta


@docx_router.get("/api/v1/docx/documents/{name}/download")
async def docx_download_endpoint(
    name: str,
    kb: str = Query(...),
    content_version: str | None = Query(default=None, min_length=1, max_length=128),
    _: None = Depends(require_bearer_token),
) -> Response:
    kb_dir = await asyncio.to_thread(resolve_kb, kb)
    try:
        raw = await asyncio.to_thread(read_document_bytes, kb_dir, name, content_version)
    except DocumentVersionChanged as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        raw,
        media_type=_DOCX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{name}.docx"'},
    )
