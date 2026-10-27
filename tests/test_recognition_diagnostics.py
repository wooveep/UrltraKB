"""Users inspect a retained recognition round without performing more work."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from click.testing import CliRunner
from recognition_fixtures import make_pdf

from ultrakb.cli import cli
from ultrakb.recognition import prepare_pdf
from ultrakb.recognition.models import RecognitionSettings
from ultrakb.recognition.ocr import GenerationProfile, OcrOutput
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.database import open_database

pytestmark = pytest.mark.integration


def _abandon_ocr_round(root, revision_id, control):
    program = """
import os, sys
from pathlib import Path
from ultrakb.recognition import prepare_pdf, RecognitionSettings
from ultrakb.storage.database import open_database
root, revision, control = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
with open_database(root, read_only=True) as db:
    identity = db.identity
def stop(image, attempt):
    control.write_text(attempt.request_id)
    os._exit(73)
prepare_pdf(root, identity, revision, operation_id='abandoned-diagnostic',
            settings=RecognitionSettings(ocr='auto', max_ocr_calls=1, max_seconds=30.0),
            ocr=stop)
"""
    child = subprocess.run(
        [sys.executable, "-c", program, str(root), revision_id, str(control)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert child.returncode == 73, child.stdout + child.stderr


def test_cli_diagnosis_links_saved_work_to_its_run_and_spent_budget(kb_dir, tmp_path):
    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    revision = CatalogStore(kb_dir, identity).admit(
        make_pdf(tmp_path / "scan.pdf", pages=["Pressure is 17 kPa. Never reverse the leads."]),
        source_key="diagnostic-source",
    )
    calls = []

    def ocr(image, attempt):
        calls.append(attempt.page)
        return OcrOutput(
            text="Pressure is 17 kPa. Never reverse the leads.",
            raw=b'{"fixture":true}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
            ),
        )

    retained = prepare_pdf(
        kb_dir,
        identity,
        revision.revision_id,
        operation_id="diagnostic-fixture",
        settings=RecognitionSettings(ocr="auto", max_ocr_calls=1, max_seconds=30.0),
        ocr=ocr,
    )
    args = ["--kb-dir", str(kb_dir), "recognition", "read", retained.request_id]
    runner = CliRunner()
    before = runner.invoke(cli, args)
    assert before.exit_code == 0, before.output

    response = runner.invoke(cli, [*args, "--diagnostics"])
    assert response.exit_code == 0, response.output
    report = json.loads(response.output)
    assert report["request_id"] == retained.request_id
    assert report["operation_id"] == "diagnostic-fixture"
    assert report["last_persisted_point"] == "frozen"
    assert report["manifest_digest"] == retained.manifest_digest
    assert report["gate"] == "ready" and report["unit_revision_id"] is None
    [run], [attempt] = report["runs"], report["attempts"]
    assert attempt["run_id"] == run["run_id"]
    assert attempt["page"] == 1 and attempt["state"] == "verified"
    assert run["state"] == "completed"
    assert run["model_budget"]["used"] == 0
    assert run["ocr_budget"]["used"] == run["ocr_budget"]["max_calls"] == 1
    assert run["model_budget"]["model_budget_id"] == run["ocr_budget"]["model_budget_id"]
    assert report["counts"] == {"runs": 1, "attempts": 1, "checkpoints": 1}
    assert report["next_step"]["requires_preview"] is True
    assert "continue_gaps" in report["next_step"]["suggested_actions"]
    after = runner.invoke(cli, args)
    assert after.exit_code == 0 and after.output == before.output
    assert calls == [1]


def test_diagnosis_limits_records_but_keeps_an_older_unknown_submission_visible(kb_dir, tmp_path):
    from recognition_cloud_fixtures import PaddleJobs

    from ultrakb.recognition.cloud import CloudOCR

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    revision = CatalogStore(kb_dir, identity).admit(
        make_pdf(
            tmp_path / "many.pdf",
            pages=[f"Physical page {n}. Pressure is {n + 10} kPa." for n in range(1, 22)],
        ),
        source_key="bounded-diagnostic",
    )
    with PaddleJobs(unknown_post=True) as service:
        cloud = CloudOCR(kb_dir, identity, endpoint=service.url + "/jobs", api_key="private-key")

        def provider(image, attempt):
            if attempt.page == 1:
                return cloud(image, attempt)
            return OcrOutput(
                text=f"Accepted fixture page {attempt.page}.",
                raw=b'{"fixture":true}',
                profile=cloud.profile,
            )

        retained = prepare_pdf(
            kb_dir,
            identity,
            revision.revision_id,
            operation_id="bounded-diagnostic",
            settings=RecognitionSettings(
                ocr="auto", route="cloud_full", max_pages=21, max_ocr_calls=21, max_seconds=60.0
            ),
            ocr=provider,
        )
        response = CliRunner().invoke(
            cli,
            ["--kb-dir", str(kb_dir), "recognition", "read", retained.request_id, "--diagnostics"],
        )
        assert response.exit_code == 0, response.output
        report = json.loads(response.output)
        assert report["record_limit"] == len(report["attempts"]) == 20
        assert report["counts"] == {"runs": 1, "attempts": 21, "checkpoints": 20}
        assert report["truncated"] == {"runs": False, "attempts": True}
        assert report["attempts"][0]["page"] == 21 and report["attempts"][-1]["page"] == 2
        assert all(a["cloud_state"] is None for a in report["attempts"])
        assert report["cloud_state_counts"] == {"unknown": 1}
        assert report["gate"] == "paused_required_body_gap"
        assert "resubmit_unknown" in report["next_step"]["suggested_actions"]
        assert [request[0] for request in service.requests] == ["POST"]


def test_http_diagnosis_distinguishes_bound_paused_body_without_exposing_connection(
    kb_dir, tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from ultrakb.api import create_app
    from ultrakb.application.documents import import_document
    from ultrakb.application.settings import apply_kb_config_patch
    from ultrakb.application.settings_data import KbConfigPatchRequest
    from ultrakb.config import register_kb_alias

    apply_kb_config_patch(
        kb_dir,
        KbConfigPatchRequest(
            kb="test",
            config={
                "ocr": {
                    "mode": "off",
                    "endpoint": "https://service.invalid/private-diagnostic-deployment/ocr",
                }
            },
            ocr_api_key="diagnostic-secret",
        ),
    )
    imported = import_document(kb_dir, make_pdf(tmp_path / "paused.pdf"))
    unit = imported.units[0]
    register_kb_alias("diagnostic-test", kb_dir)
    monkeypatch.setenv("ULTRAKB_API_TOKEN", "diagnostic-auth-token")
    headers = {"Authorization": "Bearer diagnostic-auth-token"}
    path = f"/api/v1/recognition/{unit.recovery_point}?kb=diagnostic-test"
    with TestClient(create_app()) as client:
        before = client.get(path, headers=headers)
        response = client.get(path + "&diagnostics=true", headers=headers)
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["request_id"] == unit.recovery_point
        assert report["unit_revision_id"] == unit.target_revision_id
        assert report["processing_id"]
        assert report["last_persisted_point"] == "target_bound"
        assert report["gate"] == "paused_required_body_gap"
        assert report["counts"] == {"runs": 1, "attempts": 0, "checkpoints": 0}
        assert report["automatic_work"] is False
        assert "diagnostic-secret" not in response.text
        assert "private-diagnostic-deployment" not in response.text
        after = client.get(path, headers=headers)
        assert before.status_code == after.status_code == 200
        assert before.content == after.content


def test_cli_diagnosis_reports_busy_while_the_recognition_round_is_private(kb_dir, tmp_path):
    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    revision = CatalogStore(kb_dir, identity).admit(
        make_pdf(tmp_path / "active.pdf", pages=["Pressure is 17 kPa."]),
        source_key="active-diagnostic",
    )
    observations = []

    def ocr(image, attempt):
        response = CliRunner().invoke(
            cli,
            [
                "--kb-dir",
                str(kb_dir),
                "recognition",
                "read",
                attempt.request_id,
                "--diagnostics",
            ],
        )
        observations.append(response)
        return OcrOutput(
            text="Pressure is 17 kPa.",
            raw=b'{"fixture":true}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
            ),
        )

    retained = prepare_pdf(
        kb_dir,
        identity,
        revision.revision_id,
        operation_id="active-diagnostic",
        settings=RecognitionSettings(ocr="auto", max_ocr_calls=1, max_seconds=30.0),
        ocr=ocr,
    )
    [private] = observations
    assert private.exit_code == 1
    assert "busy" in private.output.lower()
    response = CliRunner().invoke(
        cli,
        ["--kb-dir", str(kb_dir), "recognition", "read", retained.request_id, "--diagnostics"],
    )
    assert response.exit_code == 0, response.output
    assert json.loads(response.output)["counts"] == {"runs": 1, "attempts": 1, "checkpoints": 1}


def test_cli_diagnosis_keeps_a_new_target_private_until_its_recovery_round_closes(kb_dir, tmp_path):
    from contextvars import Context

    from ultrakb.application.recognition import retain_recognition
    from ultrakb.recognition.store import RecognitionStore

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    revision = CatalogStore(kb_dir, identity).admit(
        make_pdf(tmp_path / "public.pdf", "native"), source_key="public-diagnostic"
    )
    fixed = prepare_pdf(
        kb_dir, identity, revision.revision_id, operation_id="public-without-target"
    )
    args = ["--kb-dir", str(kb_dir), "recognition", "read", fixed.request_id]
    runner = CliRunner()
    before = runner.invoke(cli, args)
    assert before.exit_code == 0, before.output
    store = RecognitionStore(kb_dir, identity)
    with store.scope("private-target") as owner:
        recovered = prepare_pdf(
            kb_dir,
            identity,
            revision.revision_id,
            operation_id="public-without-target",
            owner=owner,
        )
        private_run = Context().run(runner.invoke, cli, [*args, "--diagnostics"])
        assert private_run.exit_code == 1
        assert "busy" in private_run.output.lower()
        target = retain_recognition(kb_dir, identity, recovered, owner=owner, doc_name="public")
        private = Context().run(runner.invoke, cli, [*args, "--diagnostics"])
        assert private.exit_code == 1
        assert "busy" in private.output.lower()
        assert target.processing_id not in private.output
        plain = Context().run(runner.invoke, cli, args)
        assert plain.exit_code == 0
        assert json.loads(plain.output)["frozen"] == json.loads(before.output)["frozen"]
    public = runner.invoke(cli, [*args, "--diagnostics"])
    assert public.exit_code == 0, public.output
    diagnosis = json.loads(public.output)
    assert diagnosis["processing_id"] == target.processing_id
    assert diagnosis["unit_revision_id"] == target.unit_revision_id
    with store.scope("private-target", resume=True):
        still_public = Context().run(runner.invoke, cli, args)
        assert still_public.exit_code == 0, still_public.output
        assert json.loads(still_public.output)["frozen"] == json.loads(before.output)["frozen"]


def test_diagnosing_saved_work_does_not_reconcile_another_abandoned_round(kb_dir, tmp_path):
    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    catalog = CatalogStore(kb_dir, identity)
    saved = catalog.admit(
        make_pdf(tmp_path / "saved.pdf", pages=["Pressure is 17 kPa."]), source_key="saved"
    )
    retained = prepare_pdf(
        kb_dir,
        identity,
        saved.revision_id,
        operation_id="saved-for-diagnosis",
        settings=RecognitionSettings(ocr="auto", max_ocr_calls=1, max_seconds=30.0),
        ocr=lambda image, attempt: OcrOutput(
            text="Pressure is 17 kPa.",
            raw=b'{"fixture":true}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
            ),
        ),
    )
    abandoned = catalog.admit(
        make_pdf(tmp_path / "abandoned.pdf", pages=["Do not reverse the leads."]),
        source_key="abandoned",
    )
    request_path = tmp_path / "abandoned-request.txt"
    _abandon_ocr_round(kb_dir, abandoned.revision_id, request_path)
    args = ["--kb-dir", str(kb_dir), "recognition", "read"]
    runner = CliRunner()
    known = runner.invoke(cli, [*args, retained.request_id, "--diagnostics"])
    assert known.exit_code == 0, known.output
    untouched = runner.invoke(cli, [*args, request_path.read_text(), "--diagnostics"])
    assert untouched.exit_code == 1
    assert "busy" in untouched.output.lower()
    reconciled = runner.invoke(cli, [*args, request_path.read_text()])
    assert reconciled.exit_code == 0, reconciled.output
    assert json.loads(reconciled.output)["state"] == "interrupted"
    diagnosed = runner.invoke(cli, [*args, request_path.read_text(), "--diagnostics"])
    assert diagnosed.exit_code == 0, diagnosed.output
    report = json.loads(diagnosed.output)
    assert report["last_persisted_point"] == "dispatch_intent"
    assert report["attempts"][0]["state"] == "interrupted"
    assert report["runs"][0]["ocr_budget"]["used"] == 1
    assert report["counts"] == {"runs": 1, "attempts": 1, "checkpoints": 0}


def test_unknown_cloud_submission_diagnosis_keeps_spend_and_requires_an_explicit_choice(
    kb_dir, tmp_path
):
    from recognition_cloud_fixtures import PaddleJobs

    from ultrakb.recognition.cloud import CloudOCR

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    revision = CatalogStore(kb_dir, identity).admit(
        make_pdf(tmp_path / "unknown.pdf", pages=["Pressure is 17 kPa."]),
        source_key="unknown-diagnostic",
    )
    with PaddleJobs(unknown_post=True) as service:
        retained = prepare_pdf(
            kb_dir,
            identity,
            revision.revision_id,
            operation_id="unknown-diagnostic",
            settings=RecognitionSettings(
                ocr="auto", route="cloud_full", max_ocr_calls=1, max_seconds=10.0
            ),
            ocr=CloudOCR(
                kb_dir, identity, endpoint=service.url + "/jobs", api_key="private-ocr-key"
            ),
        )
        args = [
            "--kb-dir",
            str(kb_dir),
            "recognition",
            "read",
            retained.request_id,
            "--diagnostics",
        ]
        before = CliRunner().invoke(cli, args)
        assert before.exit_code == 0, before.output
        report = json.loads(before.output)
        [attempt] = report["attempts"]
        assert attempt["cloud_state"] == "unknown" and attempt["job_known"] is False
        [run] = report["runs"]
        assert run["ocr_budget"]["used"] == 1 and run["ocr_budget"]["remaining"] == 0
        assert report["gate"] == "paused_required_body_gap"
        assert report["next_step"]["requires_preview"] is True
        assert "resubmit_unknown" in report["next_step"]["suggested_actions"]
        assert "collect_assets" not in report["next_step"]["suggested_actions"]
        assert "private-ocr-key" not in before.output
        after = CliRunner().invoke(cli, args)
        assert after.exit_code == 0 and after.output == before.output
        assert [request[0] for request in service.requests] == ["POST"]
        continued = prepare_pdf(
            kb_dir,
            identity,
            revision.revision_id,
            operation_id="continue-unknown-diagnostic",
            previous_request_id=retained.request_id,
            settings=RecognitionSettings(
                ocr="auto", route="cloud_full", max_ocr_calls=1, max_seconds=10.0
            ),
            ocr=CloudOCR(
                kb_dir,
                identity,
                endpoint=service.url + "/jobs",
                api_key="private-ocr-key",
                previous_request_id=retained.request_id,
            ),
        )
        resumed = CliRunner().invoke(
            cli,
            ["--kb-dir", str(kb_dir), "recognition", "read", continued.request_id, "--diagnostics"],
        )
        assert resumed.exit_code == 0, resumed.output
        report = json.loads(resumed.output)
        assert report["counts"]["attempts"] == 0
        assert report["cloud_state_counts"] == {"unknown": 1}
        assert report["next_step"]["suggested_actions"] == ["resubmit_unknown", "switch_route"]
        assert report["runs"][0]["ocr_budget"]["used"] == 0
        assert [request[0] for request in service.requests] == ["POST"]
        local = prepare_pdf(
            kb_dir,
            identity,
            revision.revision_id,
            operation_id="switch-local-diagnostic",
            previous_request_id=continued.request_id,
            action="switch_route",
            settings=RecognitionSettings(ocr="auto", route="local_light", max_seconds=10.0),
        )
        response = CliRunner().invoke(
            cli,
            ["--kb-dir", str(kb_dir), "recognition", "read", local.request_id, "--diagnostics"],
        )
        assert response.exit_code == 0, response.output
        assert json.loads(response.output)["next_step"]["suggested_actions"] == ["continue_gaps"]
        assert [request[0] for request in service.requests] == ["POST"]


@pytest.mark.native
def test_native_window_shows_saved_diagnosis_without_continuing_work(kb_dir, tmp_path):
    pytest.importorskip("PySide6.QtWidgets")
    from ultrakb.application.documents import import_document
    from ultrakb.application.recognition_actions import preview_recognition

    imported = import_document(kb_dir, make_pdf(tmp_path / "native.pdf"))
    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    abandoned = CatalogStore(kb_dir, identity).admit(
        make_pdf(tmp_path / "unrelated.pdf"), source_key="native-unrelated"
    )
    control = tmp_path / "native-unrelated-request.txt"
    _abandon_ocr_round(kb_dir, abandoned.revision_id, control)
    expected = tmp_path / "native-diagnostic.json"
    expected.write_text(
        json.dumps(
            {"source_id": imported.source_id, "request_id": imported.units[0].recovery_point}
        )
    )
    process = subprocess.run(
        [
            sys.executable,
            "-c",
            "import runpy,sys; from pathlib import Path; "
            "sys.path.insert(0,str(Path(sys.argv[1]).parent)); "
            "runpy.run_path(sys.argv[1])['_exercise_native_diagnosis']"
            "(Path(sys.argv[2]),Path(sys.argv[3]))",
            str(Path(__file__).resolve()),
            str(kb_dir),
            str(expected),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
    )
    assert process.returncode == 0, process.stdout + process.stderr
    unrelated = CliRunner().invoke(
        cli,
        ["--kb-dir", str(kb_dir), "recognition", "read", control.read_text(), "--diagnostics"],
    )
    assert unrelated.exit_code == 1
    assert "busy" in unrelated.output.lower()
    assert (
        preview_recognition(kb_dir, imported.source_id).request_id
        == imported.units[0].recovery_point
    )


def _exercise_native_diagnosis(root, expected_path):
    from PySide6.QtWidgets import QApplication, QPlainTextEdit, QWidget

    from ultrakb.desktop.io import LocalIO
    from ultrakb.desktop.recognition_dialog import RecognitionDialog

    expected = json.loads(expected_path.read_text())
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window.io = LocalIO(window)
    dialog = RecognitionDialog(window, root, expected["source_id"])
    try:
        dialog.show()
        end = time.monotonic() + 10
        panel = None
        while time.monotonic() < end:
            app.processEvents()
            panel = dialog.findChild(QPlainTextEdit, "recognitionDiagnostics")
            if panel and expected["request_id"] in panel.toPlainText():
                break
            time.sleep(0.01)
        assert panel is not None, "No saved recognition diagnosis is available in the window"
        index = dialog.tabs.indexOf(panel)
        assert index >= 0 and dialog.tabs.tabText(index) == "诊断与恢复"
        dialog.tabs.setCurrentIndex(index)
        app.processEvents()
        content = panel.toPlainText()
        assert panel.isReadOnly() and panel.isVisible()
        assert expected["request_id"] in content
        assert "目标已绑定" in content and "paused_required_body_gap" in content
        assert "OCR 额度" in content and "预览" in content
    finally:
        dialog.close()
        window.io.stop()
        end = time.monotonic() + 5
        while not window.io.stopped() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        assert window.io.stopped()


def test_diagnosis_names_a_verified_checkpoint_before_an_interrupted_freeze(kb_dir, tmp_path):
    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    revision = CatalogStore(kb_dir, identity).admit(
        make_pdf(
            tmp_path / "checkpoint.pdf",
            pages=["Pressure is 17 kPa.", "Do not reverse the leads."],
        ),
        source_key="checkpoint-diagnostic",
    )
    request_path = tmp_path / "checkpoint-request.txt"
    program = """
import os, sys
from pathlib import Path
from ultrakb.recognition import prepare_pdf
from ultrakb.recognition.models import RecognitionSettings
from ultrakb.recognition.ocr import GenerationProfile, OcrOutput
from ultrakb.storage.database import open_database
root, revision, control = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
with open_database(root, read_only=True) as db:
    identity = db.identity
def ocr(image, attempt):
    if attempt.page == 2:
        control.write_text(attempt.request_id)
        os._exit(73)
    return OcrOutput(text='Pressure is 17 kPa.',raw=b'{"fixture":true}',
        profile=GenerationProfile(backend='local_light',engine='fixture',artifacts={'m':'a'*64}))
prepare_pdf(root, identity, revision, operation_id='checkpoint-diagnostic',
    settings=RecognitionSettings(ocr='auto',max_ocr_calls=2,max_seconds=30.0),ocr=ocr)
"""
    child = subprocess.run(
        [sys.executable, "-c", program, str(kb_dir), revision.revision_id, str(request_path)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert child.returncode == 73, child.stdout + child.stderr
    args = ["--kb-dir", str(kb_dir), "recognition", "read", request_path.read_text()]
    runner = CliRunner()
    progress = runner.invoke(cli, args)
    assert progress.exit_code == 0, progress.output
    assert json.loads(progress.output)["state"] == "interrupted"
    diagnosed = runner.invoke(cli, [*args, "--diagnostics"])
    assert diagnosed.exit_code == 0, diagnosed.output
    report = json.loads(diagnosed.output)
    assert report["last_persisted_point"] == "verified_checkpoint"
    assert report["manifest_digest"] is report["gate"] is report["unit_revision_id"] is None
    assert report["counts"] == {"runs": 1, "attempts": 2, "checkpoints": 1}
    [run] = report["runs"]
    assert run["state"] == "interrupted" and run["ocr_budget"]["used"] == 2
    assert [(a["page"], a["state"]) for a in report["attempts"]] == [
        (2, "interrupted"),
        (1, "verified"),
    ]
    assert report["next_step"]["suggested_actions"] == ["continue_gaps"]
    after = runner.invoke(cli, args)
    assert after.exit_code == 0 and after.output == progress.output


def test_known_done_job_diagnosis_offers_asset_collection_without_querying_the_job(
    kb_dir, tmp_path
):
    from recognition_cloud_fixtures import PaddleJobs

    from ultrakb.recognition.cloud import CloudOCR

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    revision = CatalogStore(kb_dir, identity).admit(
        make_pdf(tmp_path / "assets.pdf", pages=["Pressure is 17 kPa."]),
        source_key="assets-diagnostic",
    )
    with PaddleJobs(broken_download_once=True) as service:
        retained = prepare_pdf(
            kb_dir,
            identity,
            revision.revision_id,
            operation_id="assets-diagnostic",
            settings=RecognitionSettings(
                ocr="auto", route="cloud_full", max_ocr_calls=1, max_seconds=10.0
            ),
            ocr=CloudOCR(kb_dir, identity, endpoint=service.url + "/jobs", api_key="private-key"),
        )
        requests = list(service.requests)
        response = CliRunner().invoke(
            cli,
            ["--kb-dir", str(kb_dir), "recognition", "read", retained.request_id, "--diagnostics"],
        )
        assert response.exit_code == 0, response.output
        report = json.loads(response.output)
        [attempt] = report["attempts"]
        assert attempt["cloud_state"] == "done" and attempt["job_known"] is True
        assert report["gate"] == "paused_required_body_gap"
        assert "collect_assets" in report["next_step"]["suggested_actions"]
        assert "resubmit_unknown" not in report["next_step"]["suggested_actions"]
        assert report["runs"][0]["ocr_budget"]["used"] == 1
        assert service.requests == requests
        continued = prepare_pdf(
            kb_dir,
            identity,
            revision.revision_id,
            operation_id="assets-continued-diagnostic",
            previous_request_id=retained.request_id,
            settings=RecognitionSettings(
                ocr="auto", route="cloud_full", max_ocr_calls=1, max_seconds=10.0
            ),
            ocr=CloudOCR(
                kb_dir,
                identity,
                endpoint=service.url + "/jobs",
                api_key="private-key",
                previous_request_id=retained.request_id,
            ),
        )
        requests = list(service.requests)
        response = CliRunner().invoke(
            cli,
            ["--kb-dir", str(kb_dir), "recognition", "read", continued.request_id, "--diagnostics"],
        )
        assert response.exit_code == 0, response.output
        report = json.loads(response.output)
        [attempt] = report["attempts"]
        assert attempt["cloud_state"] == "done" and attempt["job_known"] is True
        assert report["cloud_state_counts"] == {"done": 1}
        assert report["unfinished_known_jobs"] == 0
        assert report["runs"][0]["ocr_budget"]["used"] == 0
        assert service.requests == requests
        assert [r[0] for r in requests] == ["POST", "GET", "GET", "GET", "GET"]


def test_verified_capture_with_a_missing_required_image_still_offers_asset_collection(
    kb_dir, tmp_path
):
    from recognition_cloud_fixtures import PaddleJobs

    from ultrakb.recognition.cloud import CloudOCR

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    revision = CatalogStore(kb_dir, identity).admit(
        make_pdf(tmp_path / "formula.pdf", pages=["Pressure is 17 kPa."]),
        source_key="missing-image-diagnostic",
    )
    with PaddleJobs(
        markdown_text="Pressure is 17 kPa. Required equation: ![equation](formula.png)"
    ) as service:
        retained = prepare_pdf(
            kb_dir,
            identity,
            revision.revision_id,
            operation_id="missing-image-diagnostic",
            settings=RecognitionSettings(ocr="auto", route="cloud_full", max_seconds=10.0),
            ocr=CloudOCR(kb_dir, identity, endpoint=service.url + "/jobs", api_key="private-key"),
        )
        requests = list(service.requests)
        args = ["--kb-dir", str(kb_dir), "recognition", "read", retained.request_id]
        runner = CliRunner()
        before = runner.invoke(cli, args)
        response = runner.invoke(cli, [*args, "--diagnostics"])
        assert response.exit_code == 0, response.output
        report = json.loads(response.output)
        assert report["attempts"][0]["state"] == "verified"
        assert report["gate"] == "paused_required_body_gap"
        assert report["unfinished_known_jobs"] == 1
        assert "collect_assets" in report["next_step"]["suggested_actions"]
        assert runner.invoke(cli, args).output == before.output
        assert service.requests == requests


def test_ready_target_diagnosis_leads_to_downstream_only_without_new_ocr_or_target(
    kb_dir, tmp_path
):
    from ultrakb.application.documents import import_document
    from ultrakb.application.execution import ExecutionContext
    from ultrakb.application.recognition_actions import continue_recognition, preview_recognition
    from ultrakb.application.settings import apply_kb_config_patch
    from ultrakb.application.settings_data import KbConfigPatchRequest

    apply_kb_config_patch(
        kb_dir,
        KbConfigPatchRequest(kb="test", config={"ocr": {"mode": "auto", "backend": "local_light"}}),
    )
    calls = []

    def ocr(image, attempt):
        calls.append(attempt.page)
        return OcrOutput(
            text="Pressure is 17 kPa. Never reverse the leads.",
            raw=b'{"fixture":true}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
            ),
        )

    imported = import_document(
        kb_dir,
        make_pdf(tmp_path / "ready.pdf", pages=["Pressure is 17 kPa. Never reverse the leads."]),
        context=ExecutionContext(recognition_ocr=ocr, require_verified_connection=True),
    )
    unit = imported.units[0]
    assert unit.status == "awaiting_model_configuration"
    response = CliRunner().invoke(
        cli,
        ["--kb-dir", str(kb_dir), "recognition", "read", unit.recovery_point, "--diagnostics"],
    )
    assert response.exit_code == 0, response.output
    report = json.loads(response.output)
    assert report["gate"] == "ready" and report["last_persisted_point"] == "target_bound"
    assert report["next_step"]["suggested_actions"] == ["downstream_only"]
    preview = preview_recognition(kb_dir, imported.source_id, action="downstream_only")
    continued = continue_recognition(
        kb_dir,
        preview,
        context=ExecutionContext(recognition_ocr=ocr, require_verified_connection=True),
    )
    assert continued.units[0].target_revision_id == unit.target_revision_id
    assert calls == [1]
