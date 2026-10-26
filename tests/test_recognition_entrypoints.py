"""CLI, HTTP and desktop workers share the retained PDF gate and explicit actions."""

import json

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
