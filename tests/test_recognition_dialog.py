"""Native continuation keeps the confirmed operation bound to the visible choice."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from recognition_fixtures import make_pdf

from ultrakb.application.documents import import_document
from ultrakb.application.views import storage_scope
from ultrakb.config import save_config
from ultrakb.storage.database import open_database

pytestmark = [pytest.mark.integration, pytest.mark.native]


def test_latest_selected_recognition_action_is_the_one_that_executes(kb_dir, tmp_path):
    pytest.importorskip("PySide6.QtWidgets")
    save_config(
        kb_dir / ".ultrakb/config.yaml",
        {"model_policy": {"max_calls": 0, "retries": 0}, "ocr": {"mode": "off"}},
    )
    with open_database(kb_dir, read_only=True) as db:
        scope = storage_scope(kb_dir, db.identity)
    imported = import_document(kb_dir, make_pdf(tmp_path / "scan.pdf"), scope=scope)
    expected = tmp_path / "selected-action.json"
    expected.write_text(
        json.dumps(
            {
                "source_id": imported.source_id,
                "old_target": imported.units[0].target_revision_id,
            }
        )
    )
    process = subprocess.run(
        [
            sys.executable,
            "-c",
            "import runpy, sys; from pathlib import Path; "
            "sys.path.insert(0, str(Path(sys.argv[1]).parent)); "
            "runpy.run_path(sys.argv[1])['_exercise_action_change']"
            "(Path(sys.argv[2]), Path(sys.argv[3]))",
            str(Path(__file__).resolve()),
            str(kb_dir),
            str(expected),
        ],
        capture_output=True,
        text=True,
        timeout=40,
        env={
            **os.environ,
            "QT_QPA_PLATFORM": "offscreen",
            "ULTRAKB_CONFIG_DIR": str(tmp_path / "dialog-settings"),
            "PYTHON_DOTENV_DISABLED": "1",
        },
    )
    assert process.returncode == 0, process.stdout + process.stderr


def _exercise_action_change(root, expected_path):
    import time

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget

    from ultrakb.desktop.io import LocalIO
    from ultrakb.desktop.recognition_dialog import RecognitionDialog
    from ultrakb.documents import read_document_source
    from ultrakb.runtime.records import TERMINAL
    from ultrakb.runtime.tasks import TaskManager

    expected = json.loads(expected_path.read_text())
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    window = QWidget()
    window.io = LocalIO(window)
    window.manager = TaskManager(history_dir=expected_path.parent / "task-history", max_workers=1)
    with open_database(root, read_only=True) as database:
        scope = storage_scope(root, database.identity)
    dialog = RecognitionDialog(window, root, expected["source_id"], scope=scope)
    dialog.show()

    def wait(condition):
        end = time.monotonic() + 25
        while not condition():
            app.processEvents()
            time.sleep(0.01)
            assert time.monotonic() < end
        app.processEvents()

    try:
        wait(lambda: dialog.execute_button.isEnabled() and not window.io._callbacks)
        # Both public control changes occur before the next Qt delivery of an IO
        # result. The real preview read therefore cannot hide a lost selection.
        dialog.action.setCurrentIndex(dialog.action.findData("downstream_only"))
        dialog.action.setCurrentIndex(dialog.action.findData("reprocess_all"))
        wait(dialog.execute_button.isEnabled)
        assert dialog.action.currentData() == "reprocess_all"
        assert dialog.details.toPlainText().startswith("从原件重新识别全部")
        QTest.mouseClick(dialog.execute_button, Qt.MouseButton.LeftButton)
        wait(lambda: len(window.manager.tasks()) == 1)
        task_id = window.manager.tasks()[0].id
        wait(lambda: window.manager.get(task_id).state in TERMINAL)
        result = window.manager.get(task_id).results[0]
        assert result.status == "blocked", result
        [unit] = result.import_units
        assert unit.status == "paused_required_body_gap"
        assert unit.target_revision_id != expected["old_target"], (
            "The confirmed reprocess_all action must create a new processing target; "
            "downstream_only keeps the previous target"
        )
        current = read_document_source(
            root, expected["source_id"], unit_revision_id=unit.target_revision_id
        )
        original = read_document_source(
            root, expected["source_id"], unit_revision_id=expected["old_target"]
        )
        assert current["recognition"]["request_id"] != original["recognition"]["request_id"]
        assert current["recognition"]["gate"] == "paused_required_body_gap"
    finally:
        dialog.close()
        window.manager.shutdown(stop=True)
        window.io.stop()
        wait(window.io.stopped)
        assert window.manager.join(5)
