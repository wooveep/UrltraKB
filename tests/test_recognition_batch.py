"""Actual batch entrypoints keep new results private through the last worker."""

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from pydantic import SecretStr
from recognition_cloud_fixtures import PaddleJobs
from recognition_fixtures import make_pdf

from ultrakb.application.documents import import_document
from ultrakb.application.settings import apply_kb_config_patch
from ultrakb.application.settings_data import KbConfigPatchRequest
from ultrakb.application.views import storage_scope
from ultrakb.recognition import RecognitionBusy, read_result
from ultrakb.runtime.requests import ImportFile
from ultrakb.runtime.tasks import TaskManager
from ultrakb.storage.database import open_database

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("stream", ["false", "true"])
def test_http_batch_returns_busy_for_a_completed_item_until_the_batch_ends(
    kb_dir, tmp_path, monkeypatch, stream
):
    from fastapi.testclient import TestClient

    from ultrakb.api import create_app
    from ultrakb.config import register_kb_alias

    first = make_pdf(tmp_path / "first.pdf", pages=["First page A.", "First page B."])
    second = make_pdf(tmp_path / "second.pdf", pages=["Second page A.", "Second page B."])
    monkeypatch.setenv("ULTRAKB_API_TOKEN", "offline-token")
    register_kb_alias("batch-test", kb_dir)
    headers = {"Authorization": "Bearer offline-token"}
    with PaddleJobs(pause_after_downloads=2) as service:
        apply_kb_config_patch(
            kb_dir,
            KbConfigPatchRequest(
                kb="test",
                config={
                    "ocr": {
                        "mode": "auto",
                        "backend": "cloud_full",
                        "endpoint": service.url + "/jobs",
                        "limits": {"max_seconds": 40.0, "max_ocr_calls": 4},
                    }
                },
                ocr_api_key=SecretStr("offline-key"),
            ),
        )
        with TestClient(create_app()) as client, ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                client.post,
                "/api/v1/add",
                data={"kb": "batch-test", "stream": stream},
                files=[
                    ("files", (p.name, p.read_bytes(), "application/pdf")) for p in (first, second)
                ],
                headers=headers,
            )
            try:
                assert service.started.wait(20)
                with open_database(kb_dir, read_only=True) as db:
                    request = db.connection.execute(
                        "SELECT request_id FROM ukb_recognition_requests "
                        "WHERE manifest_digest IS NOT NULL ORDER BY rowid LIMIT 1"
                    ).fetchone()[0]
                response = client.get(
                    "/api/v1/recognition/" + request,
                    params={"kb": "batch-test"},
                    headers=headers,
                )
                assert response.status_code == 409, response.text
            finally:
                service.release.set()
            assert pending.result(20).status_code == 200
            response = client.get(
                "/api/v1/recognition/" + request,
                params={"kb": "batch-test"},
                headers=headers,
            )
            assert response.status_code == 200, response.text


def test_cli_directory_batch_keeps_earlier_results_busy_until_the_command_ends(kb_dir, tmp_path):
    from click.testing import CliRunner

    from ultrakb.cli import cli

    inputs = tmp_path / "inputs"
    inputs.mkdir()
    make_pdf(inputs / "first.pdf", pages=["First page A.", "First page B."])
    make_pdf(inputs / "second.pdf", pages=["Second page A.", "Second page B."])
    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    with PaddleJobs(pause_after_downloads=2) as service:
        apply_kb_config_patch(
            kb_dir,
            KbConfigPatchRequest(
                kb="test",
                config={
                    "ocr": {
                        "mode": "auto",
                        "backend": "cloud_full",
                        "endpoint": service.url + "/jobs",
                        "limits": {"max_seconds": 40.0, "max_ocr_calls": 4},
                    }
                },
                ocr_api_key=SecretStr("offline-key"),
            ),
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                CliRunner().invoke, cli, ["--kb-dir", str(kb_dir), "add", str(inputs)]
            )
            try:
                assert service.started.wait(20)
                with open_database(kb_dir, read_only=True) as db:
                    request = db.connection.execute(
                        "SELECT request_id FROM ukb_recognition_requests "
                        "WHERE manifest_digest IS NOT NULL ORDER BY rowid LIMIT 1"
                    ).fetchone()[0]
                with pytest.raises(RecognitionBusy):
                    read_result(kb_dir, identity, request)
            finally:
                service.release.set()
            result = pending.result(20)
            assert result.exit_code == 0, result.output
            assert read_result(kb_dir, identity, request).gate == "ready"


def test_desktop_batch_opens_new_results_only_after_all_workers_end(kb_dir, tmp_path):
    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    old = import_document(
        kb_dir, make_pdf(tmp_path / "old.pdf"), scope=storage_scope(kb_dir, identity)
    )
    old_request = old.units[0].recovery_point
    old_result = read_result(kb_dir, identity, old_request)
    first = make_pdf(tmp_path / "first.pdf", pages=["First page A.", "First page B."])
    second = make_pdf(tmp_path / "second.pdf", pages=["Second page A.", "Second page B."])
    with PaddleJobs(pause_after_downloads=2) as service:
        apply_kb_config_patch(
            kb_dir,
            KbConfigPatchRequest(
                kb="test",
                config={
                    "ocr": {
                        "mode": "auto",
                        "backend": "cloud_full",
                        "endpoint": service.url + "/jobs",
                        "limits": {"max_seconds": 40.0, "max_ocr_calls": 4},
                    }
                },
                ocr_api_key=SecretStr("offline-key"),
            ),
        )
        manager = TaskManager(history_dir=tmp_path / "history", max_workers=1)
        try:
            task = manager.submit(kb_dir, [ImportFile(str(first)), ImportFile(str(second))])
            assert service.started.wait(30), manager.get(task)
            end = time.monotonic() + 5
            while not manager.get(task).results and time.monotonic() < end:
                time.sleep(0.01)
            [first_unit] = manager.get(task).results[0].import_units
            with pytest.raises(RecognitionBusy):
                read_result(kb_dir, identity, first_unit.recovery_point)
            assert read_result(kb_dir, identity, old_request) == old_result
            service.release.set()
            view = manager.wait(task, timeout=30)
            assert len(view.results) == 2
            assert read_result(kb_dir, identity, first_unit.recovery_point).gate == "ready"
        finally:
            service.release.set()
            manager.shutdown(stop=True)
            assert manager.join(10)
