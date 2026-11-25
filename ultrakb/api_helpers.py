"""HTTP helpers and SSE streams used by :mod:`ultrakb.api`."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import threading
import uuid
from contextlib import aclosing, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncGenerator, AsyncIterator, Callable, Literal

import anyio
from fastapi import Depends, FastAPI, HTTPException, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from ultrakb.api_models import (
    AddFileItem,
    AddResponse,
    ChatRequest,
    DeckRequest,
    QueryRequest,
    RecompileRequest,
    RemoveRequest,
    SkillRequest,
    serialize_citations,
)
from ultrakb.api_recompile import iter_recompile
from ultrakb.api_uploads import cleanup_uploads as _cleanup_uploads
from ultrakb.api_uploads import reserve_upload
from ultrakb.api_views import resolve_api_scope
from ultrakb.api_watch_events import _stream_watch_events as _stream_watch_events
from ultrakb.application.documents import _add_for_api
from ultrakb.application.execution import ExecutionContext
from ultrakb.application.knowledge_bases import initialize_kb
from ultrakb.application.recognition_batch import import_batch
from ultrakb.application.removal import run_remove_for_api
from ultrakb.application.uploads import published_input
from ultrakb.config import (
    register_kb_alias,
    resolve_kb_alias,
)
from ultrakb.knowledge_scope import KnowledgeScope

if TYPE_CHECKING:
    from ultrakb.application.conversations import AnswerResult

security = HTTPBearer(auto_error=False)
UPLOAD_CHUNK_BYTES = 1024 * 1024
MAX_UPLOAD_FILE_BYTES = int(os.environ.get("ULTRAKB_MAX_UPLOAD_FILE_BYTES", str(100 * 1024 * 1024)))
MAX_UPLOAD_REQUEST_BYTES = int(
    os.environ.get("ULTRAKB_MAX_UPLOAD_REQUEST_BYTES", str(500 * 1024 * 1024))
)


def _configure_cors(app: FastAPI) -> None:
    """Allow browser frontends to call the API (configurable via env)."""
    raw = os.environ.get("ULTRAKB_CORS_ORIGINS", "")
    wildcard = raw.strip() == "*"
    if wildcard:
        origins = ["*"]
    else:
        origins = [o.strip() for o in raw.split(",") if o.strip()] or [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:7566",
            "http://127.0.0.1:7566",
        ]
    # A wildcard origin with credentials is insecure: any site can issue
    # credentialed cross-origin requests. Reject this combination by forcing
    # credentials off for wildcards, which still allows unauthenticated
    # cross-origin GETs but blocks cookie/token-bearing requests.
    allow_credentials = not wildcard
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=allow_credentials,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-UltraKB-Publication-ID", "X-UltraKB-Unit-Revision-ID"],
    )


def validate_bearer_token(
    scheme: str | None,
    token: str | None,
    *,
    expected_token: str | None = None,
) -> tuple[bool, str | None]:
    """Validate a Bearer authorization pair against ``expected_token`` or env."""
    expected = expected_token if expected_token is not None else os.environ.get("ULTRAKB_API_TOKEN")
    if not expected:
        return True, None
    if not scheme or scheme.lower() != "bearer" or not token or not token.strip():
        return False, "Bearer token required."
    if not hmac.compare_digest(token.strip(), expected):
        return False, "Invalid bearer token."
    return True, None


def require_bearer_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> None:
    ok, detail = validate_bearer_token(
        credentials.scheme if credentials is not None else None,
        credentials.credentials if credentials is not None else None,
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail or "Bearer token required.",
        )


def _resolve_kb(value: str) -> Path:
    try:
        kb_dir = resolve_kb_alias(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    if not _is_kb_dir(kb_dir):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Not a knowledge base: {value}",
        )
    return kb_dir


def resolve_kb(value: str) -> Path:
    """Resolve a KB alias or path, honoring ``ultrakb.api._resolve_kb`` overrides."""
    import sys

    api_module = sys.modules.get("ultrakb.api")
    if api_module is not None:
        override = getattr(api_module, "_resolve_kb", None)
        if override is not None and override is not _resolve_kb:
            return override(value)
    return _resolve_kb(value)


def _is_kb_dir(kb_dir: Path) -> bool:
    """The disposable Wiki directory is not knowledge-base identity."""
    return (kb_dir / ".ultrakb/config.yaml").is_file() and (kb_dir / ".ultrakb/kb.sqlite").is_file()


def _init_kb_for_api(
    kb_dir: Path,
    kb_name: str,
    *,
    model: str | None,
    api_key: str | None,
    openai_api_base: str | None,
) -> dict:
    """Run ``initialize_kb`` + ``register_kb_alias`` off the event loop.

    Both touch file locks (``register_kb_alias`` holds the global-config
    lock); running them in a threadpool gives each request its own
    ``threading.local`` so ``kb_ingest_lock``'s reentrancy bookkeeping is
    correct, and avoids blocking the event loop.
    """
    result = initialize_kb(
        kb_dir,
        model=model,
        api_key=api_key,
        openai_api_base=openai_api_base,
    )
    register_kb_alias(kb_name, kb_dir)
    return result


def _parse_stream_form(value: str | bool | None) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return True
    return value.strip().lower() not in {"false", "0", "no", "off"}


async def _write_upload(
    saved_path: Path,
    upload: UploadFile,
    request_bytes_so_far: int,
) -> int:
    """Stream an upload body into its owned private path.

    Runs outside the per-KB mutation lock so a large or slow upload does not
    block other same-KB mutations (lint/recompile/other adds). Returns the
    bytes written; unlinks the private file on failure.
    """
    try:
        file_bytes = 0
        with saved_path.open("wb") as handle:
            while chunk := await upload.read(UPLOAD_CHUNK_BYTES):
                file_bytes += len(chunk)
                request_bytes = request_bytes_so_far + file_bytes
                if file_bytes > MAX_UPLOAD_FILE_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=(f"Uploaded file exceeds limit of {MAX_UPLOAD_FILE_BYTES} bytes."),
                    )
                if request_bytes > MAX_UPLOAD_REQUEST_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            f"Upload request exceeds limit of {MAX_UPLOAD_REQUEST_BYTES} bytes."
                        ),
                    )
                handle.write(chunk)
    except Exception as exc:
        saved_path.unlink(missing_ok=True)
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Upload save failed: {exc}",
        ) from exc
    finally:
        await upload.close()
    return file_bytes


def _summarize_add_results(kb: str, results: list[AddFileItem]) -> AddResponse:
    from collections import Counter

    from ultrakb.llm_usage import merge_usage_receipts

    receipts = [item.model_usage for item in results if item.model_usage]
    root = Path(receipts[0]["ledger"]).parent.parent if receipts else None
    return AddResponse(
        kb=kb,
        files=results,
        added_count=sum(1 for item in results if item.status == "added"),
        skipped_count=sum(1 for item in results if item.status == "skipped"),
        failed_count=sum(1 for item in results if item.status == "failed"),
        blocked_count=sum(1 for item in results if item.status == "blocked"),
        partial_count=sum(1 for item in results if item.status == "partial"),
        source_count=len(results),
        unit_counts=dict(Counter(unit.status for item in results for unit in item.units)),
        discovery_pending_count=sum(item.discovery_pending or 0 for item in results),
        imports_pending_count=sum(item.imports_pending or 0 for item in results),
        rejected_count=sum(item.status == "rejected" for item in results),
        model_usage=merge_usage_receipts(root, receipts) if root else None,
    )


def _answer_error_response(result: AnswerResult) -> JSONResponse:
    content: dict[str, Any] = {"detail": result.error or result.status}
    if result.image_coverage:
        content.update(
            image_coverage=result.image_coverage,
            model_usage=result.model_usage,
            usage=result.usage,
        )
    return JSONResponse(status_code=500, content=content)


def _model_payload(model: BaseModel) -> dict[str, Any]:
    return model.model_dump()


def _reserve_add_uploads(
    kb_dir: Path,
    files: list[UploadFile],
) -> list[tuple[Path, str]]:
    """Reserve private paths; unfinished bodies never appear in a watched tree."""
    reserved: list[tuple[Path, str]] = []
    try:
        for upload in files:
            reserved.append(reserve_upload(upload))
    except BaseException:
        _cleanup_uploads(reserved)
        raise
    return reserved


async def _write_add_uploads(
    reserved: list[tuple[Path, str]],
    files: list[UploadFile],
) -> list[tuple[Path, str]]:
    """Stream each upload's body into its reserved path, outside the lock.

    ``reserved`` and ``files`` are parallel and in the same order (both come
    from the same request). Returns ``reserved`` unchanged so callers keep the
    ``(path, original_name)`` pairs; cleans up every reserved path on failure.
    """
    request_bytes = 0
    try:
        for (saved_path, _original), upload in zip(reserved, files):
            request_bytes += await _write_upload(saved_path, upload, request_bytes)
    except BaseException:
        _cleanup_uploads(reserved)
        raise
    return reserved


async def _run_add_uploads(
    kb: str,
    kb_dir: Path,
    saved_uploads: list[tuple[Path, str]],
    *,
    bundle=None,
    scope: KnowledgeScope | None = None,
    download_remote_assets: bool | None = None,
) -> AddResponse:
    results = []
    context = ExecutionContext()
    try:
        with import_batch(kb_dir, context) if len(saved_uploads) > 1 else nullcontext():
            for saved_path, original_name in saved_uploads:
                results.append(
                    await _add_saved_file(
                        kb_dir,
                        saved_path,
                        original_name,
                        bundle=bundle,
                        context=context,
                        scope=scope,
                        download_remote_assets=download_remote_assets,
                    )
                )
    finally:
        _cleanup_uploads(saved_uploads)
    return _summarize_add_results(kb, results)


async def _stream_add_uploads(
    kb: str,
    kb_dir: Path,
    saved_uploads: list[tuple[Path, str]],
    *,
    bundle=None,
    scope: KnowledgeScope | None = None,
    download_remote_assets: bool | None = None,
) -> AsyncIterator[str]:
    results: list[AddFileItem] = []
    context = ExecutionContext()
    try:
        with import_batch(kb_dir, context) if len(saved_uploads) > 1 else nullcontext():
            yield _sse(
                "start",
                {"endpoint": "add", "kb": kb, "file_count": len(saved_uploads)},
            )
            for saved_path, original_name in saved_uploads:
                loop = asyncio.get_running_loop()
                published: asyncio.Future[Path] = loop.create_future()
                cancelled = threading.Event()

                def on_published(path, future=published):
                    loop.call_soon_threadsafe(future.set_result, path)

                worker = asyncio.create_task(
                    _add_saved_file(
                        kb_dir,
                        saved_path,
                        original_name,
                        bundle=bundle,
                        context=context,
                        scope=scope,
                        download_remote_assets=download_remote_assets,
                        on_published=on_published,
                        cancelled=cancelled.is_set,
                    )
                )
                try:
                    pending: set[asyncio.Future[Any]] = {published, worker}
                    await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                    if published.done():
                        data = {
                            "original_name": original_name,
                            "saved_path": str(published.result()),
                        }
                        yield _sse("uploaded", data)
                        yield _sse("file_start", data)
                    item = await asyncio.shield(worker)
                finally:
                    cancelled.set()
                    # An observer disconnect cannot delete a worker's private input
                    # while it is still reading it or release its whole-unit lease.
                    with anyio.CancelScope(shield=True):
                        try:
                            await asyncio.shield(worker)
                        except Exception:
                            # The normal await reports business failures. On
                            # disconnect preserve cancellation/GeneratorExit.
                            pass
                results.append(item)
                yield _sse("file_done", _model_payload(item))
            final = _summarize_add_results(kb, results)
            yield _sse("final", _model_payload(final))
    except HTTPException as exc:
        yield _sse("error", {"message": exc.detail})
    except Exception as exc:
        yield _sse("error", {"message": f"Add failed: {exc}"})
    finally:
        _cleanup_uploads(saved_uploads)
    yield _sse("done", {})


async def _add_saved_file(
    kb_dir: Path,
    saved_path: Path,
    original_name: str,
    *,
    bundle=None,
    context: ExecutionContext | None = None,
    scope: KnowledgeScope | None = None,
    download_remote_assets: bool | None = None,
    on_published: Callable[[Path], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> AddFileItem:
    context = context or ExecutionContext()
    if cancelled is not None:
        context.cancelled = cancelled

    def consume():
        try:
            with published_input(kb_dir, saved_path, cancelled=cancelled) as owned:
                if on_published:
                    on_published(owned.path)
                result = _add_for_api(
                    owned.path,
                    kb_dir,
                    bundle=bundle,
                    context=context,
                    scope=scope,
                    download_remote_assets=download_remote_assets,
                )
                item = AddFileItem(**result.__dict__)
                item.original_name = original_name
                if item.status == "skipped":
                    owned.discard_if_unregistered()
                    item.saved_path = None
                return item
        finally:
            _cleanup_uploads([(saved_path, original_name)])

    with anyio.CancelScope(shield=True):
        return await run_in_threadpool(consume)


def _resolve_chat_focus(
    raw_focus: dict[str, Any] | list[Any] | str | None,
) -> tuple[Any, ...]:
    """Normalize structured ``ChatRequest.focus`` into typed ``DocumentIdentity`` tuples."""
    if raw_focus is None:
        return ()
    from ultrakb.application.document_actions import DocumentIdentity

    def _parse_item(item: Any) -> list[DocumentIdentity]:
        if item is None:
            return []
        if isinstance(item, DocumentIdentity):
            return [item]
        if isinstance(item, str):
            cleaned = item.strip()
            if not cleaned:
                return []
            if cleaned.startswith("source:"):
                val = cleaned.removeprefix("source:").strip()
                if not val:
                    raise ValueError("Invalid focus identifier")
                return [DocumentIdentity("source", val)]
            if cleaned.startswith("legacy:"):
                val = cleaned.removeprefix("legacy:").strip()
                if not val:
                    raise ValueError("Invalid focus identifier")
                return [DocumentIdentity("legacy", val)]
            return [DocumentIdentity("source", cleaned)]
        if isinstance(item, list):
            parsed: list[DocumentIdentity] = []
            for child in item:
                parsed.extend(_parse_item(child))
            return parsed
        if isinstance(item, dict):
            if not item:
                return []
            for collection_key in ("documents", "identities"):
                if collection_key in item:
                    collection = item[collection_key]
                    if not isinstance(collection, list):
                        raise ValueError(f"focus.{collection_key} must be a list")
                    parsed_col: list[DocumentIdentity] = []
                    for child in collection:
                        parsed_col.extend(_parse_item(child))
                    return parsed_col
            if "source_ids" in item:
                source_ids = item["source_ids"]
                if not isinstance(source_ids, list):
                    raise ValueError("focus.source_ids must be a list")
                out: list[DocumentIdentity] = []
                for sid in source_ids:
                    if not isinstance(sid, str) or not sid.strip():
                        raise ValueError("focus.source_ids entries must be non-empty strings")
                    out.append(DocumentIdentity("source", sid.strip()))
                return out
            if "kind" in item or "value" in item:
                raw_kind = item.get("kind")
                kind: Literal["source", "legacy"]
                if raw_kind is None or raw_kind == "source":
                    kind = "source"
                elif raw_kind == "legacy":
                    kind = "legacy"
                else:
                    raise ValueError(f"Unsupported focus kind: {raw_kind!r}")
                value = item.get("value") or item.get("id")
                if not isinstance(value, str) or not value.strip():
                    raise ValueError("focus value must be a non-empty string")
                return [DocumentIdentity(kind, value.strip())]
            if "source_id" in item:
                sid = item["source_id"]
                if not isinstance(sid, str) or not sid.strip():
                    raise ValueError("focus.source_id must be a non-empty string")
                return [DocumentIdentity("source", sid.strip())]
            if "hash" in item:
                digest = item["hash"]
                if not isinstance(digest, str) or not digest.strip():
                    raise ValueError("focus.hash must be a non-empty string")
                return [DocumentIdentity("legacy", digest.strip())]
            raise ValueError("Unsupported focus object shape")
        raise ValueError("focus must be a string, object, or list of document identities")

    return tuple(dict.fromkeys(_parse_item(raw_focus)))


def _sse(event: str, data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


async def _answer_stream(operation, fastapi_request: Request) -> AsyncGenerator[str, None]:
    from ultrakb.application.streams import answer_events

    stream = answer_events(operation)
    try:
        async with aclosing(stream):
            async for event in stream:
                if await fastapi_request.is_disconnected():
                    break
                if event.get("event") == "result":
                    result = event["data"]
                    if result.status != "completed":
                        yield _sse("error", {"message": result.error or result.status})
                        continue
                    data = {
                        "answer": result.answer,
                        "usage": result.usage,
                        "model_usage": result.model_usage,
                        "context": result.context,
                        "answer_outcome": result.answer_outcome,
                        "citations": serialize_citations(getattr(result, "citations", None)),
                    }
                    if result.session_id:
                        data.update(session_id=result.session_id, turn_count=result.turn_count)
                    else:
                        data["saved_path"] = result.saved_path
                    yield _sse("final", data)
                elif "event" in event:
                    yield _sse(event["event"], event.get("data", {}))
                elif "stage" in event:
                    yield _sse("progress", event)
    except Exception as exc:
        yield _sse("error", {"message": str(exc)})
    yield _sse("done", {})


async def _stream_query(
    request: QueryRequest,
    kb_dir: Path,
    fastapi_request: Request,
) -> AsyncIterator[str]:
    from ultrakb.application.conversations import ask_question
    from ultrakb.llm_execution import ensure_llm_runtime_configured

    ensure_llm_runtime_configured()
    scope = await resolve_api_scope(kb_dir, request.view_id)
    yield _sse("start", {"endpoint": "query"})
    stream = _answer_stream(
        lambda context: ask_question(
            kb_dir, request.question, save=request.save, scope=scope, context=context
        ),
        fastapi_request,
    )
    async with aclosing(stream):
        async for event in stream:
            yield event


async def _stream_chat(
    request: ChatRequest,
    kb_dir: Path,
    fastapi_request: Request,
    *,
    focus: tuple[Any, ...] = (),
) -> AsyncIterator[str]:
    from ultrakb.application.conversations import continue_conversation
    from ultrakb.llm_execution import ensure_llm_runtime_configured

    ensure_llm_runtime_configured()
    scope = await resolve_api_scope(kb_dir, request.view_id)
    new_id = None if request.session_id else uuid.uuid4().hex
    yield _sse("start", {"endpoint": "chat", "session_id": request.session_id or new_id})
    extra_kwargs: dict[str, Any] = {"focus": focus} if focus else {}
    stream = _answer_stream(
        lambda context: continue_conversation(
            kb_dir,
            request.message,
            session_id=request.session_id,
            new_session_id=new_id,
            scope=scope,
            context=context,
            **extra_kwargs,
        ),
        fastapi_request,
    )
    async with aclosing(stream):
        async for event in stream:
            yield event


async def _stream_remove(
    request: RemoveRequest,
    kb_dir: Path,
) -> AsyncIterator[str]:
    """SSE view of remove: start, plan, per-stage progress, final, done.

    Maps ``run_remove_for_api``'s status codes to events so a streaming
    client can react to ``not_found`` / ``multiple`` / ``partial`` without
    waiting on an HTTP error.
    """
    yield _sse("start", {"endpoint": "remove", "identifier": request.identifier})
    try:
        result = await run_in_threadpool(
            run_remove_for_api,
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
            yield _sse("error", {"code": 404, "message": "Document not found."})
        elif status_value == "multiple":
            yield _sse(
                "error",
                {
                    "code": 409,
                    "message": "Identifier matches multiple documents.",
                    "candidates": result.get("candidates", []),
                },
            )
        else:
            yield _sse(
                "plan",
                {
                    "name": result.get("name"),
                    "doc_name": result.get("doc_name"),
                    "actions": result.get("actions", []),
                },
            )
            if status_value == "dry_run":
                yield _sse("final", {"status": "dry_run", **result})
            else:
                yield _sse("progress", {"stage": "wiki_cleanup"})
                yield _sse("final", {"status": status_value, **result})
    except Exception as exc:
        yield _sse("error", {"message": f"Remove failed: {exc}"})
    yield _sse("done", {})


async def _stream_recompile(
    request: RecompileRequest,
    kb_dir: Path,
    mutation_lock: asyncio.Lock,
    fastapi_request: Request,
    *,
    bundle=None,
) -> AsyncIterator[str]:
    """SSE view of recompile: start, per-doc progress, final, done.

    Maps ``iter_recompile``'s events to SSE so a streaming client can react
    to ``doc`` (ok/skipped/error) and terminal ``error`` (404/409/etc.) as
    they happen, without waiting on an HTTP error.
    """
    yield _sse("start", {"endpoint": "recompile"})
    # Hold the per-KB asyncio.Lock for the entire stream so concurrent
    # same-KB recompiles are serialized before kb_ingest_lock (which uses
    # threading.local and miscounts reentrancy on the event-loop thread).
    async with mutation_lock:
        try:
            async for event in iter_recompile(
                kb_dir,
                request.doc_name,
                unit_id=request.unit_id,
                all_docs=request.all_docs,
                dry_run=request.dry_run,
                scope=await resolve_api_scope(kb_dir, request.view_id),
                refresh_schema=request.refresh_schema,
                bundle=bundle,
            ):
                # Cooperative stop: an aborting client (Stop / navigate-away)
                # must let the generator exit so ``async with mutation_lock``
                # releases the per-KB lock instead of holding it for the whole
                # (unwatched) LLM recompile.
                if await fastapi_request.is_disconnected():
                    break
                name = event.get("event")
                if name == "error":
                    yield _sse(
                        "error",
                        {
                            "code": event.get("code", 500),
                            "message": event.get("message", "Recompile failed."),
                            **(
                                {"candidates": event["candidates"]} if "candidates" in event else {}
                            ),
                        },
                    )
                elif name == "plan":
                    yield _sse("plan", {"targets": event.get("targets", [])})
                elif name == "doc":
                    yield _sse("doc", {k: v for k, v in event.items() if k != "event"})
                elif name == "final":
                    yield _sse("final", {k: v for k, v in event.items() if k != "event"})
        except Exception as exc:
            yield _sse("error", {"message": f"Recompile failed: {exc}"})
    yield _sse("done", {})


async def _iter_deck(
    request: DeckRequest, kb_dir: Path, *, bundle=None
) -> AsyncIterator[dict[str, Any]]:
    from ultrakb.api_generators import iter_generation

    async with aclosing(iter_generation(request, kb_dir, "deck", bundle=bundle)) as events:
        async for event in events:
            yield event


async def _stream_deck(
    request: DeckRequest,
    kb_dir: Path,
    mutation_lock: asyncio.Lock,
    fastapi_request: Request,
    *,
    bundle=None,
) -> AsyncIterator[str]:
    from ultrakb.api_generators import stream_generation

    async with aclosing(
        stream_generation(
            _iter_deck(request, kb_dir, bundle=bundle), mutation_lock, fastapi_request
        )
    ) as frames:
        async for frame in frames:
            yield frame


async def _iter_skill(
    request: SkillRequest, kb_dir: Path, *, bundle=None
) -> AsyncIterator[dict[str, Any]]:
    from ultrakb.api_generators import iter_generation

    async with aclosing(iter_generation(request, kb_dir, "skill", bundle=bundle)) as events:
        async for event in events:
            yield event


async def _stream_skill(
    request: SkillRequest,
    kb_dir: Path,
    mutation_lock: asyncio.Lock,
    fastapi_request: Request,
    *,
    bundle=None,
) -> AsyncIterator[str]:
    from ultrakb.api_generators import stream_generation

    async with aclosing(
        stream_generation(
            _iter_skill(request, kb_dir, bundle=bundle), mutation_lock, fastapi_request
        )
    ) as frames:
        async for frame in frames:
            yield frame
