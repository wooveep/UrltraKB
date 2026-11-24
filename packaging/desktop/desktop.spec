# Freeze the slim Python Sidecar Daemon (`UltraKBDaemon`) onedir bundle for Tauri v2,
# plus shared `UltraKBCLI` and `UltraKBAPI` dispatch bootloaders.
#
# Release 2.0.0 retired PySide6/shiboken6, the browser-free static rendering chain
# (`ultrakb/rendering/assets`), and mandatory private LibreOffice bundling.
import sqlite3
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

packaging = Path(SPECPATH)
repo = packaging.parents[1]
sys.path.insert(0, str(repo))
sys.path.insert(0, str(repo / "scripts"))
from local_vendors import verify_local_vendors
from ultrakb.storage.database import require_sqlite

verify_local_vendors(repo)

# Verify the linked SQLite runtime meets the Release 2.0.0 WAL-reset safety bar
# (libsqlite3 >= 3.51.3 or an explicitly verified backport with NO_CKPT_ON_CLOSE).
sqlite_version = require_sqlite()
sqlite_tuple = tuple(int(part) for part in sqlite_version.split("."))
if sqlite_tuple < (3, 51, 3):
    raise RuntimeError(
        f"Sidecar freeze requires bundled libsqlite3 >= 3.51.3 (found {sqlite_version})"
    )

datas = collect_data_files(
    "ultrakb",
    excludes=[
        "**/web/**",
        "**/desktop/**",
        "**/rendering/**",
        "**/office/assets/runtime/**",
    ],
)
# Conversion provenance hashes these exact helpers in both source and frozen runs.
datas += [(str(repo / "ultrakb/cnki" / name), "ultrakb/cnki") for name in ("engine.py", "worker.py")]
# CPU inference runs with a separate interpreter and needs its standalone source.
datas += [
    (str(repo / "ultrakb/recognition" / name), "ultrakb/recognition")
    for name in ("cpu_worker.py", "cpu_spacing.py", "cpu_case.py")
]
datas += [(str(packaging / "build/token-cache"), "ultrakb/token-cache")]
datas += copy_metadata("ultrakb", recursive=True)
datas += copy_metadata("pymupdf")
for skill in ("ultrakb-deck-neon", "ultrakb-deck-editorial", "ultrakb-html-critic"):
    datas.append((str(repo / "skills" / skill), "ultrakb/_skills/" + skill))

hidden = [
    "ultrakb.daemon",
    "ultrakb.cli",
    "ultrakb.api",
    "ultrakb.cnki.worker",
    "tiktoken_ext.openai_public",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
]
for package in (
    "litellm",
    "magika",
    "pageindex",
    "ctree",
    "contextdb",
    "trafilatura",
    "markitdown",
    "ultrakb.parsing",
):
    # Sidecar uses LiteLLM's model clients, never its proxy administration UI.
    datas += collect_data_files(
        package,
        excludes=["proxy/_experimental/**"] if package == "litellm" else None,
    )
    hidden += collect_submodules(package, on_error="warn once")
datas += collect_data_files("agents")

# Explicitly exclude retired Qt / GUI / static rendering stacks and optional private Office.
excludes = [
    "PySide6",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "shiboken6",
    "PyQt5",
    "PyQt6",
    "tkinter",
    "ultrakb.desktop",
    "ultrakb.rendering",
]

analysis = Analysis(
    [str(packaging / "launcher.py")],
    pathex=[str(repo)],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[str(packaging / "runtime_hook.py")],
    excludes=excludes,
    noarchive=False,
)

# Fail fast if a compliant sqlite3 native library was not collected into the Sidecar.
collected_binaries = [name.lower() for name, _, _ in analysis.binaries]
if not any("sqlite3" in name for name in collected_binaries):
    raise RuntimeError(
        "Frozen Sidecar is missing native sqlite3 shared library; "
        f"verified build sqlite3={sqlite3.sqlite_version}"
    )

# Guard against accidental Qt/PySide6 leakage into the frozen Sidecar bundle.
leaked_qt = [
    name
    for name, _, _ in (*analysis.binaries, *analysis.datas)
    if any(token in name.lower() for token in ("pyside6", "shiboken6", "qt6core", "qt6widgets"))
]
if leaked_qt:
    raise RuntimeError(f"Retired Qt/PySide6 artifacts leaked into Sidecar: {leaked_qt[:5]}")

pyz = PYZ(analysis.pure)
brand_icon = repo / "assets/brand/ultrakb-app-icon.ico"
executables = [
    EXE(
        pyz,
        analysis.scripts,
        [],
        exclude_binaries=True,
        name=name,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=True,
        disable_windowed_traceback=False,
        icon=str(brand_icon) if sys.platform == "win32" and brand_icon.is_file() else None,
        target_arch="arm64" if sys.platform == "darwin" else None,
    )
    for name in ("UltraKBDaemon", "UltraKBCLI", "UltraKBAPI")
]
COLLECT(
    *executables,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="UltraKBDaemon",
)
