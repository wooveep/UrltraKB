"""Explicit installation/import of the optional locked CPU environment."""

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from ultrakb.locks import _fsync_directory, atomic_write_json

from .cpu_profile import ENGINE_VERSION, FONT_DIGEST, MODELS, PROFILE_ID, RUNTIME_VERSION
from .local import LocalOcrUnavailable, installed_profile, profile_root


def _command(command, *, check_stop, timeout=180):
    if sys.platform != "win32" and not getattr(sys, "frozen", False):
        from ultrakb.office.processes import run_supervised

        with TemporaryDirectory(prefix="ultrakb-ocr-install-") as directory:
            try:
                run_supervised(
                    Path(sys.executable).parent,
                    Path(sys.executable).name,
                    None,
                    Path(directory),
                    {"timeout": timeout, "command": command},
                    dict(os.environ),
                    check_stop,
                )
            except Exception:
                check_stop()
                raise LocalOcrUnavailable("The locked CPU package installation failed") from None
        return
    with TemporaryDirectory(prefix="ultrakb-ocr-install-log-") as directory:
        with (Path(directory) / "install.log").open("w+b") as output:
            process = subprocess.Popen(command, stdout=output, stderr=output)
            started = time.monotonic()
            try:
                while process.poll() is None:
                    check_stop()
                    if time.monotonic() - started > timeout:
                        raise TimeoutError("Local OCR installation exceeded its bounded time")
                    time.sleep(0.05)
                if process.returncode:
                    # Installer output can include credential-bearing package-index URLs.
                    raise LocalOcrUnavailable("The locked CPU package installation failed")
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=3)


def install_local_cpu(*, destination=None, python=None, wheelhouse=None, check_stop=lambda: None):
    """Install only on this explicit call; no existing installation is overwritten.

    A supplied wheelhouse is an offline package, resolved with --no-index and the
    same mandatory hashes. Model files come from the verified RapidOCR wheel.
    """
    destination = Path(destination) if destination is not None else profile_root()
    if destination.exists():
        return installed_profile(destination)
    if python is None and getattr(sys, "frozen", False):
        raise LocalOcrUnavailable("Select a compatible private Python runtime for CPU installation")
    uv = shutil.which("uv")
    if uv is None:
        raise LocalOcrUnavailable(
            "Explicit CPU installation needs uv or an already prepared distribution"
        )
    lock = Path(__file__).with_name("assets") / "cpu-requirements.lock"
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".cpu-install-", dir=destination.parent) as directory:
        temporary = Path(directory) / "profile"
        temporary.mkdir()
        runtime = temporary / "runtime"
        info = subprocess.run(
            [
                python or sys.executable,
                "-I",
                "-c",
                "import sys,json; print(json.dumps([sys.base_prefix, list(sys.version_info[:3])]))",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        base, python_version = json.loads(info.stdout)
        base = Path(base)
        if python_version != [3, 12, 13] or not (base / "BUILD").is_file():
            raise LocalOcrUnavailable(
                "Select standalone CPython 3.12.13; "
                "the CPU package includes its private standard library"
            )
        shutil.copytree(
            base, runtime, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
        )
        executable = runtime / ("python.exe" if os.name == "nt" else "bin/python3.12")
        command = [
            uv,
            "pip",
            "install",
            "--python",
            str(executable),
            "--require-hashes",
            "--break-system-packages",
            "-r",
            str(lock),
            "--no-progress",
        ]
        if wheelhouse is not None:
            command.extend(["--no-index", "--find-links", str(Path(wheelhouse).resolve())])
        _command(command, check_stop=check_stop)
        launcher = None
        if sys.platform == "win32":
            source = Path(__file__).resolve().parents[1] / "office/launcher/Cargo.toml"
            cargo = shutil.which("cargo")
            if cargo is None:
                raise LocalOcrUnavailable(
                    "Windows installation needs the bundled Job launcher or offline "
                    "Rust build tools; import a prepared CPU package"
                )
            target = Path(directory) / "launcher-build"
            _command(
                [
                    cargo,
                    "build",
                    "--offline",
                    "--locked",
                    "--release",
                    "--manifest-path",
                    str(source),
                    "--target-dir",
                    str(target),
                ],
                check_stop=check_stop,
            )
            launcher = "cpu-launcher.exe"
            shutil.copyfile(target / "release/ultrakb-office-launcher.exe", temporary / launcher)
        candidates = list(runtime.glob("lib/python*/site-packages/rapidocr/models"))
        if sys.platform == "win32":
            candidates = list(runtime.glob("Lib/site-packages/rapidocr/models"))
        if len(candidates) != 1:
            raise LocalOcrUnavailable(
                "The CPU environment did not provide its fixed model directory"
            )
        models = temporary / "models"
        models.mkdir()
        for name, expected in MODELS.items():
            payload = (candidates[0] / name).read_bytes()
            if hashlib.sha256(payload).hexdigest() != expected:
                raise LocalOcrUnavailable("A downloaded CPU model differs from its pinned digest")
            (models / name).write_bytes(payload)
        font = (
            Path(__file__).resolve().parents[1] / "desktop/assets/fonts/SourceHanSansCN-Regular.otf"
        )
        if not font.is_file():
            font = Path(__file__).resolve().parents[2] / "assets/fonts/SourceHanSansCN-Regular.otf"
        payload = font.read_bytes()
        if hashlib.sha256(payload).hexdigest() != FONT_DIGEST:
            raise LocalOcrUnavailable("The installed CPU font differs from its pinned digest")
        (temporary / "font.otf").write_bytes(payload)
        licenses = temporary / "licenses"
        licenses.mkdir()
        shutil.copyfile(
            font.parent / "SourceHanSansCN-OFL.txt", licenses / "SourceHanSansCN-OFL.txt"
        )
        artifacts = {}
        for path in sorted(temporary.rglob("*")):
            check_stop()
            if path.is_symlink():
                if not path.resolve().is_relative_to(temporary.resolve()):
                    raise LocalOcrUnavailable(
                        "CPU distribution links must remain inside the profile"
                    )
                continue
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                artifacts[path.relative_to(temporary).as_posix()] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
        manifest = {
            "profile_id": PROFILE_ID,
            "platform": sys.platform,
            "machine": platform.machine().lower(),
            "engine_version": ENGINE_VERSION,
            "runtime_version": RUNTIME_VERSION,
            "python_version": "3.12.13",
            "python_build": (base / "BUILD").read_text().strip(),
            "python": executable.relative_to(temporary).as_posix(),
            "launcher": launcher,
            "artifacts": artifacts,
            "requirements_digest": hashlib.sha256(lock.read_bytes()).hexdigest(),
            "provenance": "PyPI locked wheel hashes; models included in RapidOCR wheel",
        }
        atomic_write_json(temporary / "profile.json", manifest)
        installed_profile(temporary)
        from .cpu_self_check import self_check

        self_check(temporary, check_stop=check_stop)
        check_stop()
        os.rename(temporary, destination)
        _fsync_directory(destination.parent)
    return installed_profile(destination)
