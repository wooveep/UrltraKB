"""Query, chat, and conversation session REST endpoints."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from threading import Event
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from ultrakb.api_helpers import (
    _answer_error_response,
    _stream_chat,
    _stream_query,
    require_bearer_token,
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
)
from ultrakb.api_views import resolve_api_scope

chat_router = APIRouter()


def _resolve_kb(kb: str):
    import ultrakb.api as api_module

    return api_module._resolve_kb(kb)


async def _session_operation(operation: Callable[[Any], Any]) -> Any:
    from ultrakb.application.execution import ExecutionContext
    from ultrakb.context.workers import run_blocking

    stopped = Event()
    context = ExecutionContext(cancelled=stopped.is_set)
    return await run_blocking(lambda: operation(context), on_cancel=stopped.set)


@chat_router.post("/api/v1/query", response_model=QueryResponse)
async def query_endpoint(
    request: QueryRequest,
    fastapi_request: Request,
    _: None = Depends(require_bearer_token),
) -> Any:
    kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
    selected = await resolve_api_scope(kb_dir, request.view_id)
    if request.stream:
        return StreamingResponse(
            _stream_query(request, kb_dir, fastapi_request), media_type="text/event-stream"
        )
    from ultrakb.application.conversations import ask_question

    try:
        result = await ask_question(kb_dir, request.question, save=request.save, scope=selected)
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
        answer_outcome=result.answer_outcome,
    )


@chat_router.post("/api/v1/chat", response_model=ChatResponse)
async def chat_endpoint(
    request: ChatRequest,
    fastapi_request: Request,
    _: None = Depends(require_bearer_token),
) -> Any:
    kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
    selected = await resolve_api_scope(kb_dir, request.view_id)
    from ultrakb.application.conversations import continue_conversation, read_conversation

    session_id = request.session_id
    if session_id is not None:
        try:
            await _session_operation(
                lambda context: read_conversation(
                    kb_dir,
                    session_id,
                    view_id=selected.view_id if selected else None,
                    scope=selected,
                    limit=1,
                    context=context,
                )
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    if request.stream:
        return StreamingResponse(
            _stream_chat(request, kb_dir, fastapi_request), media_type="text/event-stream"
        )
    try:
        result = await continue_conversation(
            kb_dir, request.message, session_id=request.session_id, scope=selected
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
        answer_outcome=result.answer_outcome,
    )


@chat_router.post("/api/v1/chat/sessions", response_model=ChatSessionListResponse)
async def chat_sessions_endpoint(
    request: ChatSessionListRequest,
    _: None = Depends(require_bearer_token),
) -> ChatSessionListResponse:
    kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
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
    kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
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
        assistant_traces=[answer.trace for answer in session.answers],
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
    kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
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
