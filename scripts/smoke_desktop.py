"""Launch a packaged Tauri application and check its visible window and bundled Sidecar."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


def _windows_has_window(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    found = False

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def inspect_window(window, _):
        nonlocal found
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(window):
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(window, title, len(title))
            found = title.value.startswith("UltraKB")
        return not found

    user32.EnumWindows(inspect_window, 0)
    return found


def _mac_has_window(pid: int) -> bool:
    import ctypes as c
    import plistlib

    frameworks = "/System/Library/Frameworks"
    quartz = c.CDLL(f"{frameworks}/CoreGraphics.framework/CoreGraphics")
    core = c.CDLL(f"{frameworks}/CoreFoundation.framework/CoreFoundation")
    quartz.CGWindowListCopyWindowInfo.argtypes = [c.c_uint32, c.c_uint32]
    quartz.CGWindowListCopyWindowInfo.restype = c.c_void_p
    core.CFPropertyListCreateData.argtypes = [
        c.c_void_p,
        c.c_void_p,
        c.c_long,
        c.c_ulong,
        c.c_void_p,
    ]
    core.CFPropertyListCreateData.restype = c.c_void_p
    core.CFDataGetLength.argtypes = core.CFDataGetBytePtr.argtypes = core.CFRelease.argtypes = [
        c.c_void_p
    ]
    core.CFDataGetLength.restype = c.c_long
    core.CFDataGetBytePtr.restype = c.c_void_p
    windows = quartz.CGWindowListCopyWindowInfo(1, 0)  # On-screen windows
    if not windows:
        return False
    data = None
    try:
        data = core.CFPropertyListCreateData(None, windows, 100, 0, None)  # XML property list
        if not data:
            return False
        rows = plistlib.loads(c.string_at(core.CFDataGetBytePtr(data), core.CFDataGetLength(data)))
        return any(
            row.get("kCGWindowOwnerPID") == pid and row.get("kCGWindowLayer") == 0 for row in rows
        )
    finally:
        if data:
            core.CFRelease(data)
        core.CFRelease(windows)


def _has_window(pid: int) -> bool:
    if sys.platform == "win32":
        return _windows_has_window(pid)
    if sys.platform == "darwin":
        return _mac_has_window(pid)
    return "UltraKB" in subprocess.check_output(["xwininfo", "-root", "-tree"], text=True)


def _windows_process_exited(pid: int) -> bool:
    rows = subprocess.check_output(
        ["tasklist.exe", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        text=True,
        errors="replace",
        timeout=5,
    )
    return not any(len(row) >= 2 and row[1] == str(pid) for row in csv.reader(rows.splitlines()))


def _verify_http(base: str, identity: dict, source_sha256: str) -> None:
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with client.open(base + "/health", timeout=3) as response:
        health = json.load(response)
    if health.get("status") != "ok" or health.get("version") != identity["version"]:
        raise RuntimeError("Unexpected health response from the packaged Sidecar")
    try:
        client.open(base + "/runtime/tasks", timeout=3).close()
    except urllib.error.HTTPError as error:
        if error.code != 401:
            raise
    else:
        raise RuntimeError("Private Sidecar routes must require Bearer authentication")

    with client.open(base + "/distribution", timeout=3) as response:
        release = json.load(response)
    if (
        release["status"] != "packaged"
        or {key: release[key] for key in identity} != identity
        or release["source_archive"]["sha256"] != source_sha256
    ):
        raise RuntimeError("The installed release manifest does not match the build receipt")
    for material in release["files"]:
        expected = "/api/v1/distribution/files/" + material["name"]
        if material["download"] != expected:
            raise RuntimeError("Distribution response advertised an unexpected file URL")
        with client.open(base.removesuffix("/api/v1") + expected, timeout=3) as response:
            if hashlib.file_digest(response, "sha256").hexdigest() != material["sha256"]:
                raise RuntimeError("Installed release material failed its checksum")


def smoke(executable: Path, receipt: dict) -> None:
    identity = {key: receipt[key] for key in ("commit", "version")}
    with tempfile.TemporaryDirectory(prefix="ultrakb-smoke-") as temporary:
        root = Path(temporary)
        environment = {
            key: value for key, value in os.environ.items() if not key.startswith("ULTRAKB_")
        }
        environment.update(
            TMPDIR=temporary,
            TEMP=temporary,
            TMP=temporary,
            XDG_CONFIG_HOME=str(root / "xdg"),
            XDG_DATA_HOME=str(root / "data"),
            XDG_CACHE_HOME=str(root / "cache"),
            ULTRAKB_CONFIG_DIR=str(root / "config"),
            ULTRAKB_KB_ROOT=str(root / "kbs"),
            PYTHON_DOTENV_DISABLED="1",
            LITELLM_LOCAL_MODEL_COST_MAP="true",
            WEBKIT_DISABLE_DMABUF_RENDERER="1",
        )
        if sys.platform == "linux":
            runtime = root / "runtime"
            runtime.mkdir(mode=0o700)
            environment["XDG_RUNTIME_DIR"] = str(runtime)
            if executable.suffix == ".AppImage":
                # Keep extracted files available until the Sidecar exits after
                # this smoke test terminates its parent. The temp dir owns them.
                environment["NO_CLEANUP"] = "1"
        application = subprocess.Popen(
            [str(executable)], cwd=root, env=environment, start_new_session=os.name != "nt"
        )
        host_pid = application.pid
        sidecar_pid = None
        try:
            deadline = time.monotonic() + 60
            base = None
            handshake = None
            while time.monotonic() < deadline and application.poll() is None:
                handshake = next(root.glob("ultrakb-sidecar-handshake-*.json"), None)
                if handshake:
                    # An AppImage launcher can fork the actual Tauri executable.
                    observed_pid = int(handshake.name.split("-")[3])
                    if observed_pid != application.pid and (
                        sys.platform != "linux" or os.getpgid(observed_pid) != application.pid
                    ):
                        raise RuntimeError("Sidecar handshake is not owned by the launched desktop")
                    host_pid = observed_pid
                if handshake and _has_window(host_pid):
                    payload = json.loads(handshake.read_text("utf-8"))
                    port, sidecar_pid = payload["port"], payload["pid"]
                    base = f"http://127.0.0.1:{port}/api/v1"
                    _verify_http(base, identity, receipt["source_sha256"])
                    print(
                        f"{executable.name}: visible window, Sidecar {identity['version']}, "
                        "verified distribution"
                    )
                    break
                time.sleep(0.25)
            else:
                reason = "window unavailable" if handshake else "Sidecar handshake unavailable"
                raise RuntimeError(
                    f"{executable.name} did not finish starting: {reason} "
                    f"(launcher exit code {application.poll()})"
                )
        finally:
            if application.poll() is None:
                try:
                    if host_pid == application.pid:
                        application.terminate()
                    else:
                        os.kill(host_pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    application.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    if os.name == "nt":
                        application.kill()
                    else:
                        os.killpg(application.pid, signal.SIGKILL)
                    application.wait(timeout=5)
        if base:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=2):
                        pass
                except (ConnectionRefusedError, TimeoutError) as error:
                    if sys.platform == "win32":
                        if _windows_process_exited(sidecar_pid):
                            break
                    elif isinstance(error, ConnectionRefusedError) and (
                        sys.platform != "linux" or not Path(f"/proc/{sidecar_pid}/exe").is_symlink()
                    ):
                        break
                time.sleep(0.25)
            else:
                raise RuntimeError("Sidecar did not shut down after the desktop exited")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    # Tauri on macOS rejects symlinks in the launch path, including /var.
    smoke(args.executable.resolve(strict=True), json.loads(args.receipt.read_text("utf-8")))


if __name__ == "__main__":
    main()
