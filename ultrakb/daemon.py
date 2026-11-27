"""Unified local Sidecar daemon for Tauri v2 and headless desktop runtimes.

Binds loopback on an ephemeral or fixed port, enforces ``ULTRAKB_API_TOKEN``
bearer authentication from the environment (never accepted on the CLI), writes
an atomic JSON handshake file ``{port, pid, version}``, monitors ``--parent-pid``
for orphan prevention, and handles graceful ``POST /api/v1/runtime/shutdown``.
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import logging
import os
import signal
import socket
import sys
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from starlette.middleware import Middleware
from starlette.responses import JSONResponse

from ultrakb import __version__
from ultrakb.api import create_app
from ultrakb.api_artifacts_router import DECK_PREVIEW_FRAME_PATH
from ultrakb.api_helpers import validate_bearer_token
from ultrakb.locks import atomic_write_json
from ultrakb.runtime.chat_outbox import ChatOutbox
from ultrakb.runtime.event_bus import RuntimeEventBus
from ultrakb.runtime.pending_control import PendingDispatcher
from ultrakb.runtime.tasks import TaskManager

logger = logging.getLogger(__name__)

_PUBLIC_PATHS = frozenset({"/api/v1/health", DECK_PREVIEW_FRAME_PATH})
_PUBLIC_PREFIXES = ("/api/v1/distribution",)


def is_process_alive(pid: int) -> bool:
    """Return True if the OS reports process ``pid`` is still alive."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        kernel32 = getattr(ctypes, "windll", None)
        if kernel32 is None:
            return True
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = kernel32.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if kernel32.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == STILL_ACTIVE
            return False
        finally:
            kernel32.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    # Guard against zombies on Linux (/proc/<pid>/stat state 'Z').
    proc_stat = Path(f"/proc/{pid}/stat")
    if proc_stat.is_file():
        try:
            text = proc_stat.read_text(encoding="utf-8", errors="ignore")
            rparen = text.rfind(")")
            if rparen != -1:
                fields = text[rparen + 2 :].split()
                if fields and fields[0] == "Z":
                    return False
        except OSError:
            pass
    return True


class ParentProcessMonitor:
    """Background watchdog triggering ``on_parent_exit`` once ``parent_pid`` vanishes."""

    def __init__(
        self,
        parent_pid: int,
        on_parent_exit: Callable[[], None],
        *,
        poll_interval: float = 0.5,
        alive_check: Callable[[int], bool] = is_process_alive,
    ) -> None:
        self.parent_pid = parent_pid
        self._on_parent_exit = on_parent_exit
        self._poll_interval = poll_interval
        self._alive_check = alive_check
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name=f"ultrakb-parent-watch-{parent_pid}",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=2.0)

    def _run(self) -> None:
        while not self._stop_event.wait(self._poll_interval):
            if not self._alive_check(self.parent_pid):
                logger.info(
                    "Parent process %d exited; initiating graceful Sidecar shutdown.",
                    self.parent_pid,
                )
                try:
                    self._on_parent_exit()
                finally:
                    return


class _BearerTokenMiddleware:
    """Enforce ``ULTRAKB_API_TOKEN`` across all non-public HTTP routes."""

    def __init__(self, app: Any, token: str) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope.get("method") == "OPTIONS":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path in _PUBLIC_PATHS or path.startswith(_PUBLIC_PREFIXES):
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers", ())}
        raw_auth = headers.get(b"authorization", b"").decode("latin-1")
        scheme, _, provided = raw_auth.partition(" ")
        ok, detail = validate_bearer_token(scheme, provided, expected_token=self.token)
        if not ok:
            response = JSONResponse(
                status_code=401,
                content={"detail": detail or "Bearer token required or invalid."},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def write_handshake_file(
    handshake_path: Path,
    *,
    port: int,
    pid: int | None = None,
    version: str | None = None,
    host: str = "127.0.0.1",
) -> dict[str, Any]:
    """Atomically persist the Sidecar handshake payload ``{port, pid, version}``."""
    payload: dict[str, Any] = {
        "port": int(port),
        "pid": os.getpid() if pid is None else int(pid),
        "version": __version__ if version is None else version,
        "host": host,
    }
    atomic_write_json(handshake_path, payload)
    return payload


def bind_tcp_socket(host: str, port: int) -> tuple[socket.socket, int]:
    """Bind a TCP listening socket, resolving ephemeral ``port=0`` immediately."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.listen(128)
    sock.setblocking(False)
    bound_port = int(sock.getsockname()[1])
    return sock, bound_port


def build_sidecar_app(
    *,
    task_manager: TaskManager | None = None,
    event_bus: RuntimeEventBus | None = None,
    pending_dispatcher: PendingDispatcher | None = None,
    chat_outbox: ChatOutbox | None = None,
    shutdown_callback: Callable[[str], None] | None = None,
    on_startup: Callable[[], None] | None = None,
    task_history_dir: Path | None = None,
    api_token: str | None = None,
) -> FastAPI:
    """Create the Sidecar FastAPI application with optional strict Bearer middleware."""
    os.environ.setdefault("OPENAI_AGENTS_DISABLE_TRACING", "1")
    app = create_app(
        task_manager=task_manager,
        event_bus=event_bus,
        pending_dispatcher=pending_dispatcher,
        chat_outbox=chat_outbox,
        shutdown_callback=shutdown_callback,
        on_startup=on_startup,
        task_history_dir=task_history_dir,
    )
    token = api_token if api_token is not None else os.environ.get("ULTRAKB_API_TOKEN")
    if token:
        # Place Bearer auth INSIDE CORSMiddleware (which is at user_middleware[0])
        # so preflight OPTIONS and 401 responses always include CORS headers.
        app.user_middleware.append(Middleware(_BearerTokenMiddleware, token=token))
        app.middleware_stack = None
    return app


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the UltraKB Sidecar daemon.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--handshake-file", type=Path, default=None)
    parser.add_argument("--parent-pid", type=int, default=None)
    parser.add_argument("--history-dir", type=Path, default=None)
    parser.add_argument("--max-workers", type=int, default=2)
    parser.add_argument("--log-level", default="warning")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for ``ultrakb-daemon``."""
    os.environ.setdefault("OPENAI_AGENTS_DISABLE_TRACING", "1")
    args = build_arg_parser().parse_args(list(argv) if argv is not None else None)
    for noisy_logger in ("markdown_it", "PIL"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)
    import uvicorn

    from ultrakb import config as cfg

    history_dir = args.history_dir or (cfg.runtime_dir() / "tasks")
    outbox_dir = history_dir.parent / "chat-outbox"
    event_bus = RuntimeEventBus()
    chat_outbox = ChatOutbox(outbox_dir)
    task_manager = TaskManager(
        history_dir=history_dir,
        max_workers=args.max_workers,
        event_bus=event_bus,
    )
    pending_dispatcher = PendingDispatcher(task_manager, chat_outbox=chat_outbox)

    sock, bound_port = bind_tcp_socket(args.host, args.port)
    server_holder: list[uvicorn.Server | None] = [None]
    shutdown_mode: list[str] = ["wait"]
    shutdown_triggered = threading.Event()

    def _trigger_shutdown(mode: str = "wait") -> None:
        if shutdown_triggered.is_set():
            return
        shutdown_mode[0] = mode
        shutdown_triggered.set()
        server = server_holder[0]
        if server is not None:
            server.should_exit = True

    def _on_startup() -> None:
        if args.handshake_file is not None:
            write_handshake_file(
                args.handshake_file,
                port=bound_port,
                pid=os.getpid(),
                version=__version__,
                host=args.host,
            )

    app = build_sidecar_app(
        task_manager=task_manager,
        event_bus=event_bus,
        pending_dispatcher=pending_dispatcher,
        chat_outbox=chat_outbox,
        shutdown_callback=_trigger_shutdown,
        on_startup=_on_startup,
        api_token=os.environ.get("ULTRAKB_API_TOKEN"),
    )

    monitor: ParentProcessMonitor | None = None
    if args.parent_pid is not None:
        monitor = ParentProcessMonitor(
            args.parent_pid,
            on_parent_exit=lambda: _trigger_shutdown("stop"),
        )
        monitor.start()

    uvicorn_config = uvicorn.Config(
        app,
        host=args.host,
        port=bound_port,
        log_level=args.log_level,
        access_log=False,
    )
    server = uvicorn.Server(uvicorn_config)
    server_holder[0] = server

    def _handle_signal(_signum: int, _frame: Any) -> None:
        _trigger_shutdown("stop")

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle_signal)
        except (ValueError, OSError):
            pass

    try:
        asyncio.run(server.serve(sockets=[sock]))
    finally:
        if monitor is not None:
            monitor.stop()
        pending_dispatcher.stop()
        task_manager.shutdown(stop=(shutdown_mode[0] == "stop"))
        task_manager.join(timeout=10.0)
        try:
            sock.close()
        except OSError:
            pass
        if args.handshake_file is not None:
            try:
                args.handshake_file.unlink(missing_ok=True)
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
