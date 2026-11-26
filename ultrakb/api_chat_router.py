"""Query, chat, and conversation session REST endpoints."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, StreamingResponse

from ultrakb.api_helpers import (
    _answer_error_response,
    _sse,
    _stream_chat,
    _stream_query,
    require_bearer_token,
    resolve_kb,
)
from ultrakb.api_models import (
    ChatRequest,
    ChatResponse,
    ChatSessionDeleteRequest,
    ChatSessionDeleteResponse,
    ChatSessionListRequest,
    ChatSessionListResponse,
    ChatSessionLoadRequest,
    ChatSessionLoadResponse,
    QueryRequest,
    QueryResponse,
    resolve_chat_focus,
    serialize_citations,
)
from ultrakb.api_views import resolve_api_scope
from ultrakb.runtime.events import RuntimeEventType

if TYPE_CHECKING:
    from ultrakb.application.document_actions import DocumentIdentity

chat_router = APIRouter()


async def _session_operation(operation: Callable[[Any], Any]) -> Any:
    from ultrakb.application.execution import ExecutionContext
    from ultrakb.context.workers import run_blocking

    stopped = Event()
    context = ExecutionContext(cancelled=stopped.is_set)
    return await run_blocking(lambda: operation(context), on_cancel=stopped.set)


def _is_kb_busy(fastapi_request: Request, kb: str, kb_dir: Path) -> bool:
    checker = getattr(fastapi_request.app.state, "is_kb_busy", None)
    if callable(checker):
        return bool(checker(kb, kb_dir))
    return False


async def _queue_chat_when_busy(
    request: ChatRequest,
    fastapi_request: Request,
    kb_dir: Path,
    *,
    view_id: str,
    after_turn: int,
    database_identity: Any,
    focus: tuple[DocumentIdentity, ...],
) -> Any:
    get_outbox = getattr(fastapi_request.app.state, "get_chat_outbox", None)
    if not callable(get_outbox):
        return None
    outbox = get_outbox()
    is_new = request.session_id is None
    target_session_id = request.session_id or uuid.uuid4().hex
    submission = await asyncio.to_thread(
        outbox.accept,
        kb_dir,
        target_session_id,
        request.message,
        new=is_new,
        after_turn=after_turn,
        view_id=view_id,
        database_identity=database_identity,
        auto_answer=True,
        focus=focus,
        answer_style=request.answer_style,
    )
    dispatcher = getattr(fastapi_request.app.state, "pending_dispatcher", None)
    if dispatcher is not None:
        dispatcher.watch(kb_dir)
    event_bus = getattr(fastapi_request.app.state, "event_bus", None)
    if event_bus is not None:
        event_bus.publish(
            RuntimeEventType.LOG_ENTRY,
            kb_id=kb_dir.name or str(kb_dir),
            session_id=target_session_id,
            level="info",
            status="queued",
            message="Chat message queued in ChatOutbox while knowledge base is busy.",
            payload={"submission_id": submission.id, "submission_order": submission.order},
        )
    receipt: dict[str, Any] = {
        "status": "queued",
        "queued": True,
        "session_id": target_session_id,
        "submission_id": submission.id,
        "submission_order": submission.order,
        "answer": "",
        "turn_count": after_turn,
        "message": "Knowledge base is busy; message queued in ChatOutbox.",
    }
    if request.stream:

        async def _queued_stream() -> AsyncIterator[str]:
            yield _sse(
                "start", {"endpoint": "chat", "session_id": target_session_id, "queued": True}
            )
            yield _sse("queued", receipt)
            yield _sse("done", {})

        return StreamingResponse(
            _queued_stream(),
            status_code=status.HTTP_202_ACCEPTED,
            media_type="text/event-stream",
        )
    return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=receipt)


@chat_router.post("/api/v1/query", response_model=QueryResponse)
async def query_endpoint(
    request: QueryRequest,
    fastapi_request: Request,
    _: None = Depends(require_bearer_token),
) -> Any:
    kb_dir = await asyncio.to_thread(resolve_kb, request.kb)
    selected = await resolve_api_scope(kb_dir, request.view_id)
    if request.stream:
        return StreamingResponse(
            _stream_query(request, kb_dir, fastapi_request), media_type="text/event-stream"
        )
    from ultrakb.application.conversations import ask_question
    from ultrakb.llm_execution import ensure_llm_runtime_configured

    ensure_llm_runtime_configured()
    query_extra: dict[str, Any] = (
        {"answer_style": request.answer_style} if request.answer_style else {}
    )
    try:
        result = await ask_question(
            kb_dir, request.question, save=request.save, scope=selected, **query_extra
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Query failed: {exc}") from exc
    if result.status != "completed":
        return _answer_error_response(result)
    return QueryResponse(
        answer=result.answer,
        usage=result.usage,
        model_usage=result.model_usage,
        image_coverage=result.image_coverage,
        saved_path=result.saved_path,
        citations=serialize_citations(getattr(result, "citations", None)),
        answer_outcome=result.answer_outcome,
    )


@chat_router.post("/api/v1/chat", response_model=ChatResponse)
async def chat_endpoint(
    request: ChatRequest,
    fastapi_request: Request,
    _: None = Depends(require_bearer_token),
) -> Any:
    kb_dir = await asyncio.to_thread(resolve_kb, request.kb)
    selected = await resolve_api_scope(kb_dir, request.view_id)
    from ultrakb.application.conversations import continue_conversation, read_conversation

    if not request.message.strip():
        raise HTTPException(status_code=400, detail="Enter a message")
    try:
        focus_identities = resolve_chat_focus(request.focus)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    session_id = request.session_id
    after_turn = 0
    if session_id is not None:
        try:
            existing = await _session_operation(
                lambda context: read_conversation(
                    kb_dir,
                    session_id,
                    view_id=selected.view_id if selected else None,
                    scope=selected,
                    limit=1,
                    context=context,
                )
            )
            after_turn = existing.total_turns
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    if await asyncio.to_thread(_is_kb_busy, fastapi_request, request.kb, kb_dir):
        queued = await _queue_chat_when_busy(
            request,
            fastapi_request,
            kb_dir,
            view_id=selected.view_id if selected else "legacy",
            after_turn=after_turn,
            database_identity=(
                selected.knowledge.identity if (selected and selected.knowledge) else None
            ),
            focus=focus_identities,
        )
        if queued is not None:
            return queued

    if request.stream:
        return StreamingResponse(
            _stream_chat(request, kb_dir, fastapi_request, focus=focus_identities),
            media_type="text/event-stream",
        )
    from ultrakb.llm_execution import ensure_llm_runtime_configured

    ensure_llm_runtime_configured()
    extra_kwargs: dict[str, Any] = {"focus": focus_identities} if focus_identities else {}
    if request.answer_style:
        extra_kwargs["answer_style"] = request.answer_style
    try:
        result = await continue_conversation(
            kb_dir,
            request.message,
            session_id=request.session_id,
            scope=selected,
            **extra_kwargs,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Chat failed: {exc}") from exc
    if result.status != "completed":
        return _answer_error_response(result)
    return ChatResponse(
        session_id=result.session_id,
        answer=result.answer,
        turn_count=result.turn_count,
        context=result.context,
        usage=result.usage,
        model_usage=result.model_usage,
        image_coverage=result.image_coverage,
        citations=serialize_citations(getattr(result, "citations", None)),
        answer_outcome=result.answer_outcome,
    )


@chat_router.post("/api/v1/chat/sessions", response_model=ChatSessionListResponse)
async def chat_sessions_endpoint(
    request: ChatSessionListRequest,
    _: None = Depends(require_bearer_token),
) -> ChatSessionListResponse:
    kb_dir = await asyncio.to_thread(resolve_kb, request.kb)
    from ultrakb.application.sessions import list_conversations

    selected = await resolve_api_scope(kb_dir, request.view_id)
    try:
        sessions = await _session_operation(
            lambda context: list_conversations(
                kb_dir,
                view_id=request.view_id,
                scope=selected,
                limit=request.limit + 1,
                after=request.after,
                context=context,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"List sessions failed: {exc}",
        ) from exc
    native = selected is not None and selected.knowledge is not None
    more = native and len(sessions) > request.limit
    sessions = sessions[: request.limit] if native else sessions
    return ChatSessionListResponse(
        kb=request.kb,
        sessions=sessions,
        next_after=sessions[-1].get("cursor") if more else None,
    )


@chat_router.post("/api/v1/chat/sessions/load", response_model=ChatSessionLoadResponse)
async def chat_session_load_endpoint(
    request: ChatSessionLoadRequest,
    _: None = Depends(require_bearer_token),
) -> ChatSessionLoadResponse:
    kb_dir = await asyncio.to_thread(resolve_kb, request.kb)
    from ultrakb.application.conversations import read_conversation

    selected = await resolve_api_scope(kb_dir, request.view_id)
    try:
        session = await _session_operation(
            lambda context: read_conversation(
                kb_dir,
                request.session_id,
                view_id=request.view_id,
                scope=selected,
                limit=request.limit,
                before=request.before,
                pending_after=request.pending_after,
                context=context,
            )
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Chat session not found: {request.session_id}",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Load session failed: {exc}",
        ) from exc
    return ChatSessionLoadResponse(
        session_id=session.id,
        title=session.title,
        turn_count=session.total_turns,
        user_turns=[user for user, _ in session.turns],
        assistant_texts=[answer for _, answer in session.turns],
        submission_ids=session.submission_ids,
        assistant_traces=[answer.trace for answer in session.answers],
        citations=[
            serialize_citations(getattr(answer, "citations", None)) for answer in session.answers
        ],
        answer_outcomes=session.answer_outcomes,
        version=session.version,
        start_ordinal=session.start_ordinal,
        older_before=session.older_before,
        incomplete=session.incomplete,
        next_pending=session.next_pending,
    )


@chat_router.post("/api/v1/chat/sessions/delete", response_model=ChatSessionDeleteResponse)
async def chat_session_delete_endpoint(
    request: ChatSessionDeleteRequest,
    _: None = Depends(require_bearer_token),
) -> ChatSessionDeleteResponse:
    kb_dir = await asyncio.to_thread(resolve_kb, request.kb)
    from ultrakb.application.sessions import delete_conversation

    selected = await resolve_api_scope(kb_dir, request.view_id)
    if selected is not None and selected.knowledge is not None and request.version is None:
        raise HTTPException(status_code=428, detail="Reload the conversation before deletion")
    try:
        result = await _session_operation(
            lambda context: delete_conversation(
                kb_dir,
                request.session_id,
                view_id=request.view_id or "legacy",
                scope=selected,
                version=request.version,
                context=context,
            )
        )
        if result.status == "conflict":
            raise HTTPException(status_code=409, detail="Conversation changed; reload it")
        deleted = result.status == "deleted"
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Delete session failed: {exc}",
        ) from exc
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Chat session not found: {request.session_id}",
        )
    return ChatSessionDeleteResponse(deleted=True)


__all__ = ["_session_operation", "chat_router"]
