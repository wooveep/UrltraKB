"""A real OS write failure must not disappear when the created KB opens."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.native]


@pytest.fixture(scope="module")
def replace_failure_library(tmp_path_factory):
    if not sys.platform.startswith("linux"):
        pytest.skip("The external ELF rename failure fixture requires Linux")
    compiler = shutil.which("cc")
    if compiler is None:
        pytest.skip("The external filesystem failure fixture requires a C compiler")
    library = tmp_path_factory.mktemp("replace-failure") / "replace-failure.so"
    subprocess.run(
        [
            compiler,
            "-shared",
            "-fPIC",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-o",
            str(library),
            str(Path(__file__).parent / "fixtures/fail_config_replace.c"),
            "-ldl",
            "-pthread",
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return library


@pytest.mark.parametrize("save_fails", [False, True], ids=["saved", "partial-save"])
def test_created_kb_reports_whether_optional_settings_were_saved(
    tmp_path, replace_failure_library, save_fails
):
    pytest.importorskip("PySide6")
    output = tmp_path / "verification"
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=".")
    env.pop("LD_PRELOAD", None)
    if save_fails:
        env.update(
            LD_PRELOAD=str(replace_failure_library),
            ULTRAKB_TEST_REPLACE_TARGET=str(
                output / "libraries/PartialSaveKB/.ultrakb/config.yaml"
            ),
            ULTRAKB_TEST_REPLACE_LOG=str(output / "replace-events.jsonl"),
        )
    result = subprocess.run(
        [sys.executable, "tests/setup_partial_save_probe.py", str(output), str(int(save_fails))],
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads((output / "result.json").read_text())
    assert report["created_kbs"] == 1 and report["recognition_work_started"] is False
    assert report["partial_save_visible"] is save_fails
