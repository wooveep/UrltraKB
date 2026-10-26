"""Real process death retains accepted pages; explicit recovery never repeats them."""

import os
import subprocess
import sys

import pytest
from test_pdf_recognition_workflow import admitted

from ultrakb.recognition import RecognitionSettings, prepare_pdf, read_result
from ultrakb.recognition.ocr import GenerationProfile, OcrOutput
from ultrakb.storage.database import open_database

pytestmark = pytest.mark.integration


def test_hard_exit_retains_pages_and_completion_only_recognizes_missing_page(tmp_path, kb_dir):
    from recognition_fixtures import make_pdf

    from ultrakb.application.recognition_reading import recognition_status
    from ultrakb.storage.catalog_store import CatalogStore

    root = kb_dir
    with open_database(root, read_only=True) as db:
        identity = db.identity
    catalog = CatalogStore(root, identity)
    revision = catalog.admit(make_pdf(tmp_path / "scan.pdf"), source_key="retained")
    program = """
import os, sys
from pathlib import Path
from ultrakb.recognition import RecognitionSettings, prepare_pdf
from ultrakb.recognition.ocr import GenerationProfile, OcrOutput
from ultrakb.storage.database import open_database
root=Path(sys.argv[1])
with open_database(root, read_only=True) as db: identity=db.identity
profile=GenerationProfile(backend="local_light",engine="fixture",artifacts={"model":"a"*64})
def ocr(image, attempt):
    if attempt.page==2: os._exit(73)
    return OcrOutput(text="Original value 17 kPa. Never reverse the leads.",
                     raw=b'{"offline":true}', profile=profile)
prepare_pdf(root,identity,sys.argv[2],operation_id="hard-exit",ocr=ocr,
            settings=RecognitionSettings(ocr="auto",max_seconds=60.0))
"""
    process = subprocess.run(
        [sys.executable, "-c", program, str(root), revision.revision_id],
        env=dict(os.environ, PYTHONPATH="."),
        timeout=30,
    )
    assert process.returncode == 73
    with open_database(root, read_only=True) as db:
        [request_id] = db.connection.execute(
            "SELECT request_id FROM ukb_recognition_requests"
        ).fetchone()
    progress = recognition_status(root, request_id)
    assert progress["state"] == "interrupted" and progress["frozen"] is None
    assert [item["page"] for item in progress["checkpoints"]] == [1]
    calls = []

    def finish(image, attempt):
        calls.append(attempt.page)
        return OcrOutput(
            text="Original value 29 kPa. Keep polarity unchanged.",
            raw=b'{"offline":true}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"m": "b" * 64}
            ),
        )

    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="explicit-new-round",
        previous_request_id=request_id,
        ocr=finish,
        settings=RecognitionSettings(ocr="auto", max_seconds=60.0),
    )
    assert calls == [2]
    assert read_result(root, identity, result.request_id).gate == "ready"
    assert b"%PDF" in catalog.read_original(revision.revision_id)[:8]


def test_new_round_inherits_only_exact_accepted_work_without_new_usage(tmp_path):
    import time

    from ultrakb.storage.checkpoint_store import CompileCheckpointStore
    from ultrakb.storage.execution_store import ExecutionStore

    root, identity, _, _ = admitted(tmp_path, "native")
    executions, checkpoints = ExecutionStore(root, identity), CompileCheckpointStore(root, identity)
    first = executions.begin("model_task", fingerprint="policy", max_calls=1)
    work = checkpoints.for_work(
        first.model_budget_id,
        object_id={"original": "fixed"},
        conditions={"prompt": "v1"},
        execution_id=first.execution_id,
    )
    work.save("summary:1", "a" * 64, {"summary": "Accepted value 17 kPa"})
    executions.finish(first.execution_id, state="failed", work_settled=True)
    new = executions.begin(
        "model_task",
        fingerprint="policy",
        max_calls=1,
        deadline_at=time.time() + 60,
        budget_route="new_user_round",
        operation_id="continue",
        action="downstream_only",
    )
    again = checkpoints.for_work(
        new.model_budget_id,
        object_id={"original": "fixed"},
        conditions={"prompt": "v1"},
        execution_id=new.execution_id,
    )
    assert again.load("summary:1", "a" * 64) == {"summary": "Accepted value 17 kPa"}
    changed = checkpoints.for_work(
        new.model_budget_id,
        object_id={"original": "fixed"},
        conditions={"prompt": "v2"},
        execution_id=new.execution_id,
    )
    assert changed.load("summary:1", "a" * 64) is None
    assert executions.budget(new.model_budget_id).used == 0


def test_shared_local_content_cache_rebinds_pages_and_survives_backup(tmp_path):
    from ultrakb.storage.maintenance import Maintenance

    root, identity, catalog, revision = admitted(tmp_path)
    calls = []

    class LocalBoundary:
        profile = GenerationProfile(
            backend="local_light", engine="fixed-test-engine", artifacts={"weights": "c" * 64}
        )

        def __call__(self, image, attempt):
            calls.append(attempt.page)
            return OcrOutput(
                text="Measured pressure is 17 kPa. Never invert the leads.",
                raw=b'{"offline":true}',
                profile=self.profile,
            )

    settings = RecognitionSettings(ocr="auto", max_seconds=60.0)
    one = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="first",
        settings=settings,
        ocr=LocalBoundary(),
    )
    second_revision = catalog.admit(tmp_path / "manual.pdf", source_key="another-source")
    two = prepare_pdf(
        root,
        identity,
        second_revision.revision_id,
        operation_id="second",
        settings=settings,
        ocr=LocalBoundary(),
    )
    assert calls == [1, 2]
    assert (
        read_result(root, identity, one.request_id).source_revision_id
        != read_result(root, identity, two.request_id).source_revision_id
    )
    snapshot = tmp_path / "backup"
    Maintenance(root, identity).backup(snapshot)
    with open_database(snapshot, read_only=True, sealed_archive=True) as db:
        assert db.connection.execute("SELECT count(*) FROM ukb_recognition_reuses").fetchone() == (
            2,
        )
    from ultrakb.storage.blobs import blob_path

    # A backup is a sealed archive. Its manifest and every retained asset are present.
    frozen = read_result(root, identity, two.request_id)
    assert all(blob_path(snapshot, a.digest).is_file() for a in frozen.assets)


@pytest.mark.parametrize("public_history", [False, True])
def test_new_checkpoints_under_a_recovery_claim_are_private_until_it_closes(
    tmp_path, monkeypatch, public_history
):
    from contextvars import Context

    from ultrakb.recognition.store import RecognitionBusy, RecognitionStore

    root, identity, catalog, revision = admitted(tmp_path)
    settings = RecognitionSettings(ocr="auto")
    phase, calls = ["first"], {name: [] for name in ("history", "first", "resume", "foreign")}

    class LocalBoundary:
        profile = GenerationProfile(
            backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
        )

        def __call__(self, image, attempt):
            calls[phase[0]].append(attempt.page)
            if phase[0] == "first" and attempt.page == 2:
                raise OSError("injected missing second page")
            return OcrOutput(
                text="Verified pressure is 17 kPa. Never reverse the leads.",
                raw=b'{"fixture":true}',
                profile=self.profile,
            )

    freeze, interrupted = RecognitionStore.freeze, []
    if public_history:
        phase[0] = "history"
        history = prepare_pdf(
            root,
            identity,
            revision.revision_id,
            operation_id="public-history",
            settings=settings,
            ocr=LocalBoundary(),
        )
        phase[0] = "first"

    def fail_freeze(self, frozen, owner):
        interrupted.append(frozen.request_id)
        raise OSError("injected freeze failure")

    monkeypatch.setattr(RecognitionStore, "freeze", fail_freeze)
    with pytest.raises(OSError, match="injected freeze failure"):
        prepare_pdf(
            root,
            identity,
            revision.revision_id,
            operation_id="interrupted",
            settings=settings,
            ocr=LocalBoundary(),
        )
    foreign_revision = catalog.admit(tmp_path / "manual.pdf", source_key="foreign")

    def reopen_original():
        with RecognitionStore(root, identity).scope("interrupted", resume=True):
            pass

    def observe_before_freeze(self, frozen, owner):
        if frozen.request_id == interrupted[0]:
            with pytest.raises(RecognitionBusy):
                Context().run(reopen_original)
            phase[0] = "foreign"
            Context().run(
                prepare_pdf,
                root,
                identity,
                foreign_revision.revision_id,
                operation_id="foreign",
                settings=settings,
                ocr=LocalBoundary(),
            )
            if public_history:
                assert not calls["foreign"], "Already public fixed content stays reusable"
            else:
                assert 2 in calls["foreign"], "The recovered second page is still private"
        return freeze(self, frozen, owner)

    monkeypatch.setattr(RecognitionStore, "freeze", observe_before_freeze)
    phase[0] = "resume"
    with RecognitionStore(root, identity).scope("recover-original") as owner:
        result = prepare_pdf(
            root,
            identity,
            revision.revision_id,
            operation_id="interrupted",
            settings=settings,
            ocr=LocalBoundary(),
            owner=owner,
        )
        with pytest.raises(RecognitionBusy):
            Context().run(reopen_original)
        with pytest.raises(RecognitionBusy):
            Context().run(read_result, root, identity, result.request_id)
    assert calls["resume"] == ([] if public_history else [2])
    assert read_result(root, identity, result.request_id).gate == "ready"
    if public_history:
        with RecognitionStore(root, identity).scope("public-history", resume=True):
            assert Context().run(read_result, root, identity, history.request_id).gate == "ready"


@pytest.mark.parametrize("exit_at", ["before_scope", "after_scope"])
def test_public_continue_recovers_process_death_at_controller_lifetime_gaps(
    kb_dir, tmp_path, exit_at
):
    from recognition_fixtures import make_pdf

    from ultrakb.application.documents import import_document
    from ultrakb.application.execution import ExecutionContext
    from ultrakb.application.recognition_actions import continue_recognition, preview_recognition
    from ultrakb.application.settings import apply_kb_config_patch
    from ultrakb.application.settings_data import KbConfigPatchRequest
    from ultrakb.application.views import storage_scope

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    original = import_document(
        kb_dir, make_pdf(tmp_path / "scan.pdf"), scope=storage_scope(kb_dir, identity)
    )
    apply_kb_config_patch(kb_dir, KbConfigPatchRequest(kb="test", config={"ocr": {"mode": "auto"}}))
    preview = preview_recognition(kb_dir, original.source_id, scope=storage_scope(kb_dir, identity))
    captured = tmp_path / "preview.json"
    captured.write_text(preview.model_dump_json())
    program = """
import os, sys
from pathlib import Path
from unittest.mock import patch
from ultrakb.application.execution import ExecutionContext
from ultrakb.application.recognition_actions import RecognitionPreview, continue_recognition
from ultrakb.application.views import storage_scope
from ultrakb.recognition.ocr import GenerationProfile, OcrOutput
from ultrakb.recognition.store import RecognitionStore
from ultrakb.storage.database import open_database
from ultrakb.storage.execution_store import ExecutionStore
root=Path(sys.argv[1])
with open_database(root,read_only=True) as db: identity=db.identity
preview=RecognitionPreview.model_validate_json(Path(sys.argv[2]).read_text())
def ocr(image, attempt):
    return OcrOutput(text="Verified pressure is 17 kPa. Never reverse the leads.",
                     raw=b'{"fixture":true}', profile=GenerationProfile(
                         backend="local_light",engine="fixture",artifacts={"m":"a"*64}))
def die(*args, **kwargs): os._exit(73)
def fail_freeze(*args, **kwargs): raise OSError("injected freeze failure")
before=sys.argv[3]=="before_scope"
with (patch.object(RecognitionStore,"scope" if before else "freeze",die if before else fail_freeze),
      patch.object(ExecutionStore,"finish",die),
      patch("ultrakb.application.recognition.main_model_ready",return_value=False)):
    continue_recognition(root,preview,context=ExecutionContext(recognition_ocr=ocr),
                         scope=storage_scope(root,identity))
"""
    process = subprocess.run(
        [sys.executable, "-c", program, str(kb_dir), str(captured), exit_at],
        timeout=30,
        capture_output=True,
        text=True,
    )
    assert process.returncode == 73, process.stderr
    calls = []

    def ocr(image, attempt):
        calls.append(attempt.page)
        return OcrOutput(
            text="Verified pressure is 17 kPa. Never reverse the leads.",
            raw=b'{"fixture":true}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
            ),
        )

    result = continue_recognition(
        kb_dir,
        preview,
        context=ExecutionContext(recognition_ocr=ocr),
        scope=storage_scope(kb_dir, identity),
    )
    assert result.units[0].status == "awaiting_model_configuration"
    assert calls == ([1, 2] if exit_at == "before_scope" else [])
    with open_database(kb_dir, read_only=True) as db:
        executions = db.connection.execute(
            "SELECT e.state,e.model_budget_id FROM ukb_executions e JOIN ukb_user_rounds u "
            "ON u.application_task_id=e.application_task_id WHERE u.operation_id=? "
            "ORDER BY e.sequence",
            (preview.operation_id,),
        ).fetchall()
    assert [row[0] for row in executions] == ["interrupted", "completed"]
    assert executions[0][1] == executions[1][1]
