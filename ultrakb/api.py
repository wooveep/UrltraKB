"""FastAPI REST & Sidecar service factory for UltraKB."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, status
from starlette.concurrency import run_in_threadpool

from ultrakb.api_admin_router import admin_router
from ultrakb.api_chat_router import _session_operation as _session_operation
from ultrakb.api_chat_router import chat_router
from ultrakb.api_config import apply_kb_config_patch, read_kb_config
from ultrakb.api_config_router import config_router
from ultrakb.api_connections_router import connections_router
from ultrakb.api_documents_router import documents_router
from ultrakb.api_graph import graph_router
from ultrakb.api_helpers import (
    _configure_cors,
    _init_kb_for_api,
    require_bearer_token,
    resolve_kb,
)
from ultrakb.api_helpers import _resolve_kb as _resolve_kb
from ultrakb.api_ingest_router import build_ingest_router
from ultrakb.api_kbs import _list_knowledge_bases
from ultrakb.api_kbs_router import kbs_router
from ultrakb.api_lint import run_lint_report as run_lint_report
from ultrakb.api_models import (
    EnvWritten,
    InitRequest,
    InitResponse,
    KbConfigPatchRequest,
    KbConfigResponse,
    KbListResponse,
    MetaResponse,
)
from ultrakb.api_output import output_router
from ultrakb.api_pages_router import pages_router
from ultrakb.api_pending import pending_router
from ultrakb.api_recognition import recognition_router
from ultrakb.api_recompile import iter_recompile as iter_recompile
from ultrakb.api_runtime_router import build_runtime_router
from ultrakb.api_watch_router import SidecarWatchCoordinator, build_watch_router
from ultrakb.application.removal import run_remove_for_api as run_remove_for_api
from ultrakb.config import resolve_init_kb_dir, validate_kb_name
from ultrakb.runtime.chat_outbox import ChatOutbox
from ultrakb.runtime.event_bus import RuntimeEventBus
from ultrakb.runtime.pending_control import PendingDispatcher
from ultrakb.runtime.tasks import TaskManager

logger = logging.getLogger(__name__)


def create_app(
    *,
    task_manager: TaskManager | None = None,
    event_bus: RuntimeEventBus | None = None,
    pending_dispatcher: PendingDispatcher | None = None,
    chat_outbox: ChatOutbox | None = None,
    shutdown_callback: Callable[[str], None] | None = None,
    on_startup: Callable[[], None] | None = None,
    task_history_dir: Path | None = None,
) -> FastAPI:
    """Create an isolated FastAPI app with REST and Sidecar runtime routers."""
    bus = event_bus or RuntimeEventBus()
    managed_tasks: list[TaskManager | None] = [task_manager]
    owns_task_manager = task_manager is None
    managed_outbox: list[ChatOutbox | None] = [chat_outbox]

    def _get_task_manager() -> TaskManager:
        current = managed_tasks[0]
        if current is None:
            from ultrakb import config as cfg

            history = task_history_dir or (cfg.runtime_dir() / "tasks")
            current = TaskManager(history_dir=history, event_bus=bus)
            managed_tasks[0] = current
        return current

    def _get_chat_outbox() -> ChatOutbox:
        current = managed_outbox[0]
        if current is None:
            from ultrakb import config as cfg

            outbox_dir = (
                task_history_dir.parent / "chat-outbox"
                if task_history_dir is not None
                else cfg.runtime_dir() / "chat-outbox"
            )
            current = ChatOutbox(outbox_dir)
            managed_outbox[0] = current
        return current

    dispatcher = pending_dispatcher or PendingDispatcher(
        _get_task_manager,
        chat_outbox=_get_chat_outbox,
    )
    watch_coordinator = SidecarWatchCoordinator(
        _get_task_manager,
        event_bus=bus,
        pending_dispatcher=dispatcher,
    )

    kb_mutation_locks: dict[str, asyncio.Lock] = {}

    def _kb_mutation_lock(kb: str) -> asyncio.Lock:
        lock = kb_mutation_locks.get(kb)
        if lock is None:
            lock = asyncio.Lock()
            kb_mutation_locks[kb] = lock
        return lock

    def _is_kb_busy(kb: str, kb_dir: Path) -> bool:
        lock = kb_mutation_locks.get(kb)
        if lock is not None and lock.locked():
            return True
        current_tm = managed_tasks[0]
        if current_tm is not None and current_tm.has_work(kb_dir):
            if not current_tm.has_only_concurrent_import_work(kb_dir):
                return True
        outbox = managed_outbox[0]
        return outbox is not None and outbox.has_pending(kb_dir)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not os.environ.get("ULTRAKB_API_TOKEN"):
            logger.warning(
                "ULTRAKB_API_TOKEN is not set — the REST API is unauthenticated. "
                "This is fine for local use; set ULTRAKB_API_TOKEN to require a "
                "bearer token before exposing the server on a reachable interface."
            )
        dispatcher.start()
        if on_startup is not None:
            on_startup()
        try:
            yield
        finally:
            await asyncio.to_thread(dispatcher.stop)
            await asyncio.to_thread(watch_coordinator.stop_all)
            if owns_task_manager and managed_tasks[0] is not None:
                tm = managed_tasks[0]
                await asyncio.to_thread(tm.shutdown, stop=True)
                await asyncio.to_thread(tm.join, 5.0)

    app = FastAPI(title="UltraKB API", lifespan=lifespan)
    app.state.event_bus = bus
    app.state.get_task_manager = _get_task_manager
    app.state.get_chat_outbox = _get_chat_outbox
    app.state.pending_dispatcher = dispatcher
    app.state.watch_registry = watch_coordinator.native_registry
    app.state.watch_coordinator = watch_coordinator
    app.state.kb_mutation_lock = _kb_mutation_lock
    app.state.is_kb_busy = _is_kb_busy

    from ultrakb.api_distribution import install_distribution_routes

    install_distribution_routes(app)

    _configure_cors(app)
    app.include_router(graph_router)
    from ultrakb.api_artifacts_router import artifacts_router
    from ultrakb.api_docx_router import docx_router

    app.include_router(output_router)
    app.include_router(artifacts_router)
    app.include_router(docx_router)
    app.include_router(config_router)
    app.include_router(kbs_router)
    app.include_router(pages_router)
    app.include_router(documents_router)
    app.include_router(pending_router)
    app.include_router(recognition_router)
    from ultrakb.api_refresh import refresh_router

    app.include_router(refresh_router)
    from ultrakb.api_tasks import tasks_router

    app.include_router(tasks_router)
    from ultrakb.api_storage import storage_router

    app.include_router(storage_router)
    app.include_router(chat_router)
    app.include_router(build_ingest_router(_kb_mutation_lock))
    app.include_router(build_watch_router(watch_coordinator))
    app.include_router(
        build_runtime_router(
            _get_task_manager,
            bus,
            pending_dispatcher=dispatcher,
            shutdown_callback=shutdown_callback,
        )
    )
    app.include_router(connections_router)
    app.include_router(admin_router)

    @app.get("/api/v1/kbs", response_model=KbListResponse)
    async def list_kbs_endpoint(
        _: None = Depends(require_bearer_token),
    ) -> KbListResponse:
        return KbListResponse(**(await asyncio.to_thread(_list_knowledge_bases)))

    @app.get("/api/v1/meta", response_model=MetaResponse)
    async def meta_endpoint(
        _: None = Depends(require_bearer_token),
    ) -> MetaResponse:
        from ultrakb import __version__

        return MetaResponse(version=__version__)

    @app.get("/api/v1/kb/config", response_model=KbConfigResponse)
    async def kb_config_get_endpoint(
        kb: str = Query(...),
        _: None = Depends(require_bearer_token),
    ) -> KbConfigResponse:
        from ultrakb.storage.database import StorageFormatError

        try:
            return await run_in_threadpool(
                read_kb_config, (await asyncio.to_thread(resolve_kb, kb))
            )
        except StorageFormatError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"知识库「{kb}」存储状态异常（{exc}），"
                    "请前往「配置中心 → 知识库与外观」执行存储修复，或切换其他知识库。"
                ),
            ) from exc

    @app.patch("/api/v1/kb/config", response_model=KbConfigResponse)
    async def kb_config_patch_endpoint(
        request: KbConfigPatchRequest,
        _: None = Depends(require_bearer_token),
    ) -> KbConfigResponse:
        from ultrakb.storage.database import StorageFormatError

        kb_dir = await asyncio.to_thread(resolve_kb, request.kb)
        try:
            async with _kb_mutation_lock(request.kb):
                await run_in_threadpool(apply_kb_config_patch, kb_dir, request)
            return await run_in_threadpool(read_kb_config, kb_dir)
        except StorageFormatError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"知识库「{request.kb}」存储状态异常（{exc}），请先执行存储修复。",
            ) from exc

    @app.post("/api/v1/init", response_model=InitResponse)
    async def init_endpoint(
        request: InitRequest,
        _: None = Depends(require_bearer_token),
    ) -> InitResponse:
        try:
            kb_name = validate_kb_name(request.kb)
            kb_dir = await asyncio.to_thread(resolve_init_kb_dir, kb_name, request.path)
            result = await run_in_threadpool(
                _init_kb_for_api,
                kb_dir,
                kb_name,
                model=request.model,
                api_key=request.api_key,
                openai_api_base=request.openai_api_base,
                open_existing=request.open_existing,
            )
        except (ValueError, FileExistsError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Init failed: {exc}",
            ) from exc

        return InitResponse(
            kb=kb_name,
            created=bool(result["created"]),
            env_written=EnvWritten(**result["env_written"]),
            message=str(result["message"]),
            upgraded_from=result.get("upgraded_from"),
        )

    @app.api_route(
        "/api/{path:path}",
        methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"],
    )
    async def api_not_found(path: str) -> Any:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not found",
        )

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the UltraKB REST API.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=7566)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    import uvicorn

    uvicorn.run(
        "ultrakb.api:create_app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        factory=True,
    )


if __name__ == "__main__":
    main()
