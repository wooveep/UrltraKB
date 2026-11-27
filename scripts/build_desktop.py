"""Freeze the checked-out application using the provisioned, locked environment."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

from desktop_contents import deduplicate_entrypoints
from export_desktop_source import verify_source
from local_vendors import verify_local_vendors

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging/desktop"


def main() -> None:
    identity = verify_source(ROOT)
    verify_local_vendors(ROOT)
    if version("ultrakb") != identity["version"]:
        raise ValueError("Install this exported source with its recorded version before freezing")
    cache = PACKAGING / "build/token-cache"
    cache.mkdir(parents=True, exist_ok=True)
    environment = dict(os.environ, TIKTOKEN_CACHE_DIR=str(cache))
    # Tiktoken verifies the downloaded vocabulary against its pinned hashes.
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import tiktoken; "
            "[tiktoken.get_encoding(e) for e in "
            "('cl100k_base', 'o200k_base', 'p50k_base', 'r50k_base')]",
        ],
        env=environment,
        check=True,
    )

    environment.update(LITELLM_LOCAL_MODEL_COST_MAP="True", OTEL_SDK_DISABLED="true")
    if os.name == "nt":
        # Windows 11 supplies API sets/UCRT. Do not discover downlevel shim
        # DLLs from unrelated SDKs or developer utilities on the launch PATH.
        windows = Path(os.environ["SystemRoot"])
        environment["PATH"] = os.pathsep.join(
            map(
                str,
                (Path(sys.executable).parent, Path(sys.base_prefix), windows / "System32", windows),
            )
        )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--distpath",
            str(PACKAGING / "dist"),
            "--workpath",
            str(PACKAGING / "build/freeze"),
            str(PACKAGING / "desktop.spec"),
        ],
        cwd=ROOT,
        env=environment,
        check=True,
    )
    if verify_source(ROOT) != identity:
        raise ValueError("Source identity changed during the build")
    program = PACKAGING / "dist/UltraKBDaemon"
    daemon = program / ("UltraKBDaemon.exe" if os.name == "nt" else "UltraKBDaemon")
    # The pinned CPython may link SQLite into libpython. Verify the actual
    # frozen runtime on every platform, regardless of how SQLite is linked.
    frozen_sqlite = subprocess.check_output(
        [str(daemon), "--verify-sqlite"], cwd=ROOT, env=environment, text=True
    ).strip()
    if frozen_sqlite != sqlite3.sqlite_version:
        raise ValueError(f"Frozen SQLite {frozen_sqlite} differs from {sqlite3.sqlite_version}")
    print(f"Verified frozen SQLite {frozen_sqlite}")
    built_in_decks = sorted((ROOT / "skills").glob("ultrakb-deck-*/SKILL.md"))
    for skill in built_in_decks:
        frozen = program / "_internal/ultrakb/_skills" / skill.parent.name
        for material in skill.parent.rglob("*"):
            if (
                material.is_file()
                and material.read_bytes()
                != (frozen / material.relative_to(skill.parent)).read_bytes()
            ):
                raise ValueError(f"Frozen Deck theme differs from source: {material}")
    if sys.platform == "linux":
        saved = deduplicate_entrypoints(program)
        print(f"Shared identical Linux entry points: {saved / 1024**2:.1f} MiB saved")


if __name__ == "__main__":
    main()
