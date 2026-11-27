"""Freeze the slim Python Sidecar (`UltraKBDaemon`) with optional document helper checks."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit

from desktop_platform import desktop_target
from prepare_office_runtime import verify

ROOT = Path(__file__).resolve().parents[1]
logger = logging.getLogger(__name__)


def _digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def download(url: str, target: Path, expected: str) -> None:
    if target.exists() and _digest(target) == expected:
        return
    temporary = target.with_suffix(target.suffix + ".download")
    logger.info("Fetching pinned resource: %s", target.name)
    with urllib.request.urlopen(url, timeout=60) as response, temporary.open("wb") as output:
        shutil.copyfileobj(response, output)
    if _digest(temporary) != expected:
        temporary.unlink()
        raise ValueError(f"Checksum mismatch: {target.name}")
    temporary.replace(target)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--office-only", action="store_true", help="Verify Office without freezing")
    args = parser.parse_args()
    target = desktop_target()

    def run(script: str, *arguments: object) -> None:
        subprocess.run(
            [sys.executable, str(ROOT / "scripts" / script), *map(str, arguments)],
            cwd=ROOT,
            check=True,
        )

    if args.office_only:
        if target.name not in {"debian-amd64", "windows-x64", "macos-arm64"}:
            parser.error("This native target has no pinned Office runtime")
        lock = json.loads((ROOT / "ultrakb/office/runtime-lock.json").read_text("utf-8"))
        cache = args.cache_dir.resolve() / "office"
        cache.mkdir(parents=True, exist_ok=True)
        artifacts = []
        for key in (sys.platform, "source"):
            record = lock[key]
            path = cache / Path(urlsplit(record["url"]).path).name
            try:
                download(record["url"], path, record["sha256"])
            except HTTPError as error:
                if error.code not in {404, 410}:
                    raise
                download(lock["archive_urls"][key], path, record["sha256"])
            verify(path, record)
            artifacts.append(path)
        run(
            "build_office_desktop.py",
            "--office-archive",
            artifacts[0],
            "--office-source",
            artifacts[1],
            "--verify-only",
        )
        return

    if target.system in {"Linux", "Windows"}:
        run("prepare_cfb_helper.py")
    # Release 2.0.0 unbundles private LibreOffice from the base Sidecar build;
    # freeze the slim UltraKBDaemon onedir directly across all four platforms.
    run("build_desktop.py")


if __name__ == "__main__":
    main()
