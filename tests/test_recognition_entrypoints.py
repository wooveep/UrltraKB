"""CLI, HTTP and desktop workers share the retained PDF gate and explicit actions."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient
from recognition_fixtures import make_pdf

from ultrakb.application.documents import import_document
from ultrakb.application.recognition_actions import preview_recognition
from ultrakb.application.views import storage_scope
from ultrakb.storage.database import open_database

pytestmark = pytest.mark.integration


def test_three_adapters_keep_paused_body_and_original_without_any_models(
    kb_dir, tmp_path, monkeypatch
):
    from ultrakb.api import create_app
    from ultrakb.cli import cli
    from ultrakb.config import register_kb_alias
    from ultrakb.runtime.requests import ContinueRecognition
    from ultrakb.runtime.tasks import TaskManager

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    original = make_pdf(tmp_path / "manual.pdf")
    imported = import_document(kb_dir, original, scope=storage_scope(kb_dir, identity))
    original.unlink()
    cli_args = ["--kb-dir", str(kb_dir), "recognition"]
    preview = CliRunner().invoke(cli, [*cli_args, "preview", imported.source_id])
    assert preview.exit_code == 0, preview.output
    intent = tmp_path / "preview.json"
    intent.write_text(preview.output)
    continued = CliRunner().invoke(cli, [*cli_args, "continue", str(intent)])
    assert continued.exit_code == 0, continued.output
    assert json.loads(continued.output)["units"][0]["status"] == "paused_required_body_gap"
    register_kb_alias("recognition-test", kb_dir)
    monkeypatch.setenv("ULTRAKB_API_TOKEN", "recognition-offline-token")
    headers = {"Authorization": "Bearer recognition-offline-token"}
    with TestClient(create_app()) as client:
        unauthorized = client.post(
            "/api/v1/recognition/preview", json={"source_id": imported.source_id}
        )
        assert unauthorized.status_code == 401
        preview = client.post(
            "/api/v1/recognition/preview",
            json={"kb": "recognition-test", "source_id": imported.source_id},
            headers=headers,
        )
        assert preview.status_code == 200, preview.text
        continued = client.post(
            "/api/v1/recognition/continue",
            json={"kb": "recognition-test", "preview": preview.json()},
            headers=headers,
        )
        assert continued.status_code == 200, continued.text
        [unit] = continued.json()["units"]
        assert unit["status"] == "paused_required_body_gap"
        read = client.get(
            "/api/v1/recognition/" + unit["recovery_point"],
            params={"kb": "recognition-test"},
            headers=headers,
        )
        assert read.status_code == 200, read.text
        assert len(read.json()["frozen"]["pages"]) == 2
    preview = preview_recognition(kb_dir, imported.source_id, scope=storage_scope(kb_dir, identity))
    request = ContinueRecognition(preview.model_dump_json())
    manager = TaskManager(history_dir=tmp_path / "desktop-history", max_workers=1)
    try:
        task = manager.submit(kb_dir, [request], require_verified_connection=True)
        view = manager.wait(task, timeout=30)
        result = view.results[0]
    finally:
        manager.shutdown(stop=True)
        assert manager.join(5)
    assert result.status == "blocked"
    assert result.import_units[0].status == "paused_required_body_gap"
    with open_database(kb_dir, read_only=True) as db:
        assert db.connection.execute("SELECT count(*) FROM ukb_usage_requests").fetchone() == (0,)
        assert db.connection.execute("SELECT count(*) FROM ukb_index_revisions").fetchone() == (0,)
        assert db.connection.execute(
            "SELECT count(*) FROM ukb_recognition_cloud_submissions"
        ).fetchone() == (0,)


def test_document_list_keeps_a_paused_pdf_readable_without_offering_knowledge(kb_dir, tmp_path):
    from ultrakb.application.document_actions import document_inventory

    with open_database(kb_dir, read_only=True) as db:
        scope = storage_scope(kb_dir, db.identity)
    original = make_pdf(tmp_path / "scan.pdf")
    imported = import_document(kb_dir, original, scope=scope)
    assert imported.units[0].status == "paused_required_body_gap"

    [row] = document_inventory(kb_dir, scope=scope)
    assert row.status == "识别暂停"
    assert row.actions["read"].allowed
    assert row.actions["retry"].allowed
    assert not row.actions["ask"].allowed
    assert not row.actions["recompile"].allowed


def test_retained_pdf_reading_exposes_its_fixed_required_gaps(kb_dir, tmp_path):
    from ultrakb.documents import read_document_source

    with open_database(kb_dir, read_only=True) as db:
        scope = storage_scope(kb_dir, db.identity)
    original = make_pdf(tmp_path / "scan.pdf")
    imported = import_document(kb_dir, original, scope=scope)
    original.unlink()
    [unit] = imported.units

    source = read_document_source(
        kb_dir, imported.source_id, unit_revision_id=unit.target_revision_id, scope=scope
    )
    assert source is not None
    summary = source["recognition"]
    assert summary["request_id"] == unit.recovery_point
    assert summary["classification"] == "scan_only"
    assert summary["gate"] == "paused_required_body_gap"
    assert [
        (gap["page"], gap["status"], gap["required"])
        for gap in summary["gaps"]
        if gap["kind"] == "body"
    ] == [(1, "not_attempted", True), (2, "not_attempted", True)]


def test_retained_reader_does_not_adopt_a_later_recognition_manifest(kb_dir, tmp_path):
    from ultrakb.application.recognition_actions import continue_recognition
    from ultrakb.documents import read_document_source

    with open_database(kb_dir, read_only=True) as db:
        scope = storage_scope(kb_dir, db.identity)
    imported = import_document(kb_dir, make_pdf(tmp_path / "scan.pdf"), scope=scope)
    old_target = imported.units[0].target_revision_id
    before = read_document_source(
        kb_dir, imported.source_id, unit_revision_id=old_target, scope=scope
    )["recognition"]
    preview = preview_recognition(kb_dir, imported.source_id, action="reprocess_all", scope=scope)
    continued = continue_recognition(kb_dir, preview, scope=scope)
    new_target = continued.units[0].target_revision_id
    assert new_target != old_target
    current = read_document_source(
        kb_dir, imported.source_id, unit_revision_id=new_target, scope=scope
    )["recognition"]
    assert current["request_id"] != before["request_id"]
    assert current["manifest_digest"] != before["manifest_digest"]
    assert (
        read_document_source(kb_dir, imported.source_id, unit_revision_id=old_target, scope=scope)[
            "recognition"
        ]
        == before
    )


def test_http_source_reader_preserves_required_gaps_and_fixed_history(
    kb_dir, tmp_path, monkeypatch
):
    from ultrakb.api import create_app
    from ultrakb.config import register_kb_alias

    with open_database(kb_dir, read_only=True) as db:
        scope = storage_scope(kb_dir, db.identity)
    original = make_pdf(tmp_path / "scan.pdf")
    imported = import_document(kb_dir, original, scope=scope)
    original.unlink()
    [old_unit] = imported.units
    register_kb_alias("recognition-reader", kb_dir)
    monkeypatch.setenv("ULTRAKB_API_TOKEN", "recognition-offline-token")
    headers = {"Authorization": "Bearer recognition-offline-token"}
    selected = {
        "kb": "recognition-reader",
        "hash": imported.source_id,
        "unit_revision_id": old_unit.target_revision_id,
    }
    with TestClient(create_app()) as client:
        response = client.post("/api/v1/document/source", json=selected, headers=headers)
        assert response.status_code == 200, response.text
        before = response.json()["recognition"]
        assert before["request_id"] == old_unit.recovery_point
        assert before["gate"] == "paused_required_body_gap"
        assert before["classification"] == "scan_only"
        assert [(gap["page"], gap["required"]) for gap in before["gaps"]] == [
            (1, True),
            (2, True),
        ]
        preview = client.post(
            "/api/v1/recognition/preview",
            json={
                "kb": "recognition-reader",
                "source_id": imported.source_id,
                "action": "reprocess_all",
            },
            headers=headers,
        )
        assert preview.status_code == 200, preview.text
        continued = client.post(
            "/api/v1/recognition/continue",
            json={"kb": "recognition-reader", "preview": preview.json()},
            headers=headers,
        )
        assert continued.status_code == 200, continued.text
        [new_unit] = continued.json()["units"]
        assert new_unit["target_revision_id"] != old_unit.target_revision_id
        historical = client.post("/api/v1/document/source", json=selected, headers=headers)
        assert historical.status_code == 200, historical.text
        assert historical.json()["recognition"] == before
        current = client.post(
            "/api/v1/document/source",
            json={**selected, "unit_revision_id": new_unit["target_revision_id"]},
            headers=headers,
        )
        assert current.status_code == 200, current.text
        after = current.json()["recognition"]
        assert after["request_id"] == new_unit["recovery_point"] != before["request_id"]
        assert after["manifest_digest"] != before["manifest_digest"]
    with open_database(kb_dir, read_only=True) as db:
        assert db.connection.execute("SELECT count(*) FROM ukb_usage_requests").fetchone() == (0,)
        assert db.connection.execute(
            "SELECT count(*) FROM ukb_recognition_attempts"
        ).fetchone() == (0,)


@pytest.mark.native
def test_native_source_reader_explains_a_paused_pdf(kb_dir, tmp_path):
    pytest.importorskip("PySide6.QtWidgets")
    with open_database(kb_dir, read_only=True) as db:
        scope = storage_scope(kb_dir, db.identity)
    imported = import_document(kb_dir, make_pdf(tmp_path / "scan.pdf"), scope=scope)
    expected = tmp_path / "reader-target.json"
    expected.write_text(
        json.dumps(
            {
                "source_id": imported.source_id,
                "unit_revision_id": imported.units[0].target_revision_id,
            }
        )
    )
    process = subprocess.run(
        [
            sys.executable,
            "-c",
            "import runpy, sys; from pathlib import Path; "
            "sys.path.insert(0, str(Path(sys.argv[1]).parent)); "
            "runpy.run_path(sys.argv[1])['_exercise_paused_reader']"
            "(Path(sys.argv[2]), Path(sys.argv[3]))",
            str(Path(__file__).resolve()),
            str(kb_dir),
            str(expected),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        env={
            **os.environ,
            "QT_QPA_PLATFORM": "offscreen",
            "ULTRAKB_CONFIG_DIR": str(tmp_path / "reader-settings"),
            "PYTHON_DOTENV_DISABLED": "1",
        },
    )
    assert process.returncode == 0, process.stdout + process.stderr


def _exercise_paused_reader(root, expected_path):
    import time
    from types import SimpleNamespace

    from PySide6.QtWidgets import QApplication, QLabel, QWidget

    from ultrakb.desktop.io import LocalIO
    from ultrakb.desktop.source_reader import show_source
    from ultrakb.documents import read_document_view

    expected = json.loads(expected_path.read_text())
    display = read_document_view(
        root, expected["source_id"], unit_revision_id=expected["unit_revision_id"]
    )
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window.io = LocalIO(window)
    window.read_scope = display.scope
    window.appearance = SimpleNamespace(dark=False)
    window.zoom = SimpleNamespace(currentData=lambda: 1)
    window._follow_link = lambda url: None
    dialog = show_source(window, root, display)
    try:
        app.processEvents()
        labels = "\n".join(
            label.text() for label in dialog.findChildren(QLabel) if label.isVisible()
        )
        assert "识别暂停" in labels, labels
        assert "必要正文" in labels, labels
        assert "未完成物理页：1、2" in labels, labels
        assert "尚未发布" in labels, labels
    finally:
        dialog.close()
        window.io.stop()
        end = time.monotonic() + 5
        while not window.io.stopped() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        assert window.io.stopped()
