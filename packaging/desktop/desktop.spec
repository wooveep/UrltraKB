# Build the actual desktop, CLI, REST and acceptance entry points together.
import json
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

packaging = Path(SPECPATH)
repo = packaging.parents[1]
sys.path.insert(0, str(repo / "scripts"))
from local_vendors import verify_local_vendors

verify_local_vendors(repo)
assets = repo / "ultrakb/rendering/assets"
if not (assets / "manifest.json").is_file():
    raise RuntimeError("Run scripts/prepare_desktop_assets.py before freezing")
datas = collect_data_files(
    "ultrakb",
    excludes=[
        "**/web/**", "**/rendering/assets/**", "**/office/assets/runtime/**",
        "**/desktop/assets/fonts/**", "**/rust-helper/**",
    ],
)
datas += [(str(assets), "ultrakb/rendering/assets")]
# The prepared sidecar needs its Python files and shared libraries as well as data.
office = repo / "ultrakb/office/assets/runtime"
if office.is_dir():
    datas += [(str(office), "ultrakb/office/assets/runtime")]
# Conversion provenance hashes these exact helpers in both source and frozen runs.
datas += [(str(repo / "ultrakb/cnki" / name), "ultrakb/cnki") for name in ("engine.py", "worker.py")]
# CPU inference runs with a separate interpreter and needs its standalone source.
datas += [
    (str(repo / "ultrakb/recognition" / name), "ultrakb/recognition")
    for name in ("cpu_worker.py", "cpu_spacing.py", "cpu_case.py")
]
# The manifest is the runtime whitelist; reference fonts stay in the source tree.
fonts = json.loads((repo / "assets/fonts/manifest.json").read_text("utf-8"))
font_files = {"manifest.json", "README.md"} | {f[k] for f in fonts for k in ("file", "license")}
datas += [
    (str(repo / "assets/fonts" / name), "ultrakb/desktop/assets/fonts")
    for name in sorted(font_files)
]
datas += [(str(packaging / "build/token-cache"), "ultrakb/token-cache")]
datas += copy_metadata("ultrakb", recursive=True)
datas += copy_metadata("pymupdf")
for skill in ("ultrakb-deck-neon", "ultrakb-deck-editorial", "ultrakb-html-critic"):
    datas.append((str(repo / "skills" / skill), "ultrakb/_skills/" + skill))
hidden = ["ultrakb.cli", "ultrakb.api", "ultrakb.cnki.worker", "tiktoken_ext.openai_public"]
for package in ("litellm", "magika", "pageindex", "ctree", "contextdb", "trafilatura", "markitdown"):
    # The desktop uses LiteLLM's model clients, never its proxy administration UI.
    datas += collect_data_files(
        package, excludes=["proxy/_experimental/**"] if package == "litellm" else None,
    )
    hidden += collect_submodules(package, on_error="warn once")
datas += collect_data_files("agents")

analysis = Analysis(
    [str(packaging / "launcher.py")],
    pathex=[str(repo)],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[str(packaging / "runtime_hook.py")],
    excludes=["PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick"],
    noarchive=False,
)
pyz = PYZ(analysis.pure)
executables = [
    EXE(
        pyz, analysis.scripts, [], exclude_binaries=True, name=name,
        debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
        console=name != "UltraKB", disable_windowed_traceback=False,
        icon=str(repo / "ultrakb/desktop/assets/brand/ultrakb-app-icon.ico")
        if sys.platform == "win32" else None,
        target_arch="arm64" if sys.platform == "darwin" else None,
    )
    for name in ("UltraKB", "UltraKBCLI", "UltraKBAPI", "UltraKBVerify")
]
COLLECT(*executables, analysis.binaries, analysis.datas, strip=False, upx=False, name="UltraKB")
