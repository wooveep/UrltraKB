"""Run uv with the CPython build pinned for offline regression and desktop packaging."""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def release_python_environment(source: Path, cache: Path) -> dict[str, str]:
    lock = source / "packaging/desktop/cpython-20260623.json"
    return {
        "UV_PYTHON_DOWNLOADS_JSON_URL": lock.resolve().as_uri(),
        "UV_PYTHON_INSTALL_DIR": str(cache.resolve() / lock.stem),
        "UV_MANAGED_PYTHON": "true",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, default=ROOT / "build/packages")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not args.command:
        parser.error("a uv command is required")
    env = dict(os.environ, **release_python_environment(ROOT, args.cache_dir))
    raise SystemExit(subprocess.run(args.command, env=env, check=False).returncode)


if __name__ == "__main__":
    main()
