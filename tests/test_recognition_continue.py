"""One explicit user intent completes retained gaps with a new idempotent round."""

from contextlib import nullcontext

import pytest
from recognition_fixtures import make_pdf

from ultrakb.application.documents import import_document
from ultrakb.application.execution import ExecutionContext
from ultrakb.application.settings import apply_kb_config_patch
from ultrakb.application.settings_data import KbConfigPatchRequest
from ultrakb.application.views import storage_scope
from ultrakb.recognition import read_result
from ultrakb.recognition.ocr import GenerationProfile, OcrOutput
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.database import open_database

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("task_ids", [(None, None), ("1" * 32, "2" * 32)])
@pytest.mark.parametrize("batched", [False, True])
def test_response_loss_after_target_commit_resumes_the_same_preview(
    kb_dir, tmp_path, monkeypatch, task_ids, batched
):
    from ultrakb.application.recognition_actions import continue_recognition, preview_recognition
    from ultrakb.application.recognition_batch import batch_member, import_batch
    from ultrakb.recognition.store import RecognitionBusy, RecognitionStore

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    original = import_document(
        kb_dir, make_pdf(tmp_path / "scan.pdf"), scope=storage_scope(kb_dir, identity)
    )
    apply_kb_config_patch(kb_dir, KbConfigPatchRequest(kb="test", config={"ocr": {"mode": "auto"}}))
    preview = preview_recognition(kb_dir, original.source_id, scope=storage_scope(kb_dir, identity))
    calls = []

    def ocr(image, attempt):
        calls.append(attempt.page)
        return OcrOutput(
            text="Retained measurement: pressure is 17 kPa. Do not reverse the leads.",
            raw=b'{"fixture":true}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
            ),
        )

    save = RecognitionStore.record_outcome

    def lose_response(*args):
        raise OSError("injected response loss after target commit")

    monkeypatch.setattr(RecognitionStore, "record_outcome", lose_response)

    def invoke(task_id):
        context = ExecutionContext(
            recognition_ocr=ocr,
            usage_task_id=task_id,
            usage_unit_id="0" if task_id else None,
        )
        with (
            import_batch(kb_dir, context) if batched else nullcontext(),
            batch_member(kb_dir, context),
        ):
            result = continue_recognition(
                kb_dir, preview, context=context, scope=storage_scope(kb_dir, identity)
            )
            if batched:
                from contextvars import Context

                with pytest.raises(RecognitionBusy):
                    Context().run(
                        continue_recognition,
                        kb_dir,
                        preview,
                        scope=storage_scope(kb_dir, identity),
                    )
            return result

    with pytest.raises(OSError, match="injected response loss"):
        invoke(task_ids[0])
    committed = CatalogStore(kb_dir, identity).unit_for_source(original.source_id, key="body")
    monkeypatch.setattr(RecognitionStore, "record_outcome", save)
    result = invoke(task_ids[1])
    assert calls == [1, 2]
    assert result.units[0].target_revision_id == committed.unit_revision_id
    assert CatalogStore(kb_dir, identity).unit(committed.unit_id).generation == committed.generation


def test_continue_uses_retained_original_new_round_and_one_fixed_target_on_double_click(
    kb_dir, tmp_path
):
    from ultrakb.application.recognition_actions import continue_recognition, preview_recognition

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    source = make_pdf(tmp_path / "original.pdf")
    old = import_document(kb_dir, source, scope=storage_scope(kb_dir, identity))
    [old_unit] = old.units
    old_frozen = read_result(kb_dir, identity, old_unit.recovery_point)
    source.unlink()
    apply_kb_config_patch(kb_dir, KbConfigPatchRequest(kb="test", config={"ocr": {"mode": "auto"}}))
    preview = preview_recognition(kb_dir, old.source_id, scope=storage_scope(kb_dir, identity))
    calls = []

    def ocr(image, attempt):
        calls.append(attempt.page)
        return OcrOutput(
            text="Retained verified transcription of physical page " + str(attempt.page),
            raw=b'{"offline":true}',
            profile=GenerationProfile(
                backend="local_light",
                engine="fixture",
                artifacts={"model": "a" * 64},
            ),
        )

    first = continue_recognition(
        kb_dir,
        preview,
        context=ExecutionContext(recognition_ocr=ocr),
        scope=storage_scope(kb_dir, identity),
    )
    second = continue_recognition(
        kb_dir,
        preview,
        context=ExecutionContext(recognition_ocr=ocr),
        scope=storage_scope(kb_dir, identity),
    )
    assert calls == [1, 2]
    assert first.units[0].status == "awaiting_model_configuration", first.message
    assert first.units[0].target_revision_id == second.units[0].target_revision_id
    catalog = CatalogStore(kb_dir, identity)
    assert catalog.unit(first.units[0].unit_id).generation == 2
    assert read_result(kb_dir, identity, old_unit.recovery_point) == old_frozen


@pytest.mark.parametrize("external_publication", [False, True])
@pytest.mark.parametrize("action", ["continue_gaps", "downstream_only"])
def test_lost_outcome_recovers_only_the_operations_own_committed_publication(
    kb_dir, tmp_path, monkeypatch, external_publication, action
):
    from ultrakb.application import recognition_downstream, storage_ingestion
    from ultrakb.application.recognition_actions import continue_recognition, preview_recognition
    from ultrakb.recognition.store import RecognitionStore
    from ultrakb.storage.catalog_store import CatalogConflict
    from ultrakb.storage.knowledge_store import KnowledgeStore

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    original = import_document(
        kb_dir, make_pdf(tmp_path / "native.pdf", "native"), scope=storage_scope(kb_dir, identity)
    )
    preview = preview_recognition(
        kb_dir, original.source_id, action=action, scope=storage_scope(kb_dir, identity)
    )
    knowledge = KnowledgeStore(kb_dir, identity)
    publications = []
    compile_unit = storage_ingestion.compile_stored_unit

    def publish_without_model(scope, ready, context, catalog, revision, target):
        if target.unit_revision_id not in scope.knowledge.unit_revisions():
            prepared = knowledge.prepare_revision(
                {}, expected=scope.publication_id, unit_revisions=(target.unit_revision_id,)
            )
            publication = knowledge.publish(
                prepared, execution_id=context.storage_execution.execution_id
            )
            publications.append(publication.publication_id)
            scope = storage_scope(kb_dir, identity, publication_id=publication.publication_id)
        return compile_unit(scope, ready, context, catalog, revision, target)

    monkeypatch.setattr("ultrakb.application.recognition.main_model_ready", lambda context: True)
    monkeypatch.setattr(recognition_downstream, "main_model_ready", lambda context: True)
    monkeypatch.setattr(storage_ingestion, "compile_stored_unit", publish_without_model)
    monkeypatch.setattr(recognition_downstream, "compile_stored_unit", publish_without_model)
    record_owner, record_name = (
        (recognition_downstream, "record")
        if action == "downstream_only"
        else (RecognitionStore, "record_outcome")
    )
    record = getattr(record_owner, record_name)

    def lose_response(*args):
        raise OSError("injected loss after publication")

    monkeypatch.setattr(record_owner, record_name, lose_response)
    with pytest.raises(OSError, match="injected loss after publication"):
        continue_recognition(kb_dir, preview, scope=storage_scope(kb_dir, identity))
    monkeypatch.setattr(record_owner, record_name, record)
    target = CatalogStore(kb_dir, identity).unit_for_source(original.source_id, key="body")
    if external_publication:
        prepared = knowledge.prepare_revision(
            {}, expected=publications[0], unit_revisions=(target.unit_revision_id,)
        )
        knowledge.publish(prepared)
        with pytest.raises(CatalogConflict):
            continue_recognition(kb_dir, preview, scope=storage_scope(kb_dir, identity))
        return
    result = continue_recognition(kb_dir, preview, scope=storage_scope(kb_dir, identity))
    assert result.publication_id == publications[0]
    assert result.units[0].status == "completed"
    assert result.units[0].target_revision_id == target.unit_revision_id
    assert len(publications) == 1
    assert CatalogStore(kb_dir, identity).unit(target.unit_id).generation == target.generation


def test_local_reparse_and_downstream_only_do_not_repeat_recognition(kb_dir, tmp_path):
    from ultrakb.application.recognition_actions import continue_recognition, preview_recognition

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    apply_kb_config_patch(kb_dir, KbConfigPatchRequest(kb="test", config={"ocr": {"mode": "auto"}}))
    calls = []

    def ocr(image, attempt):
        calls.append(attempt.page)
        return OcrOutput(
            text="Measured value is 17 kPa. Never reverse the leads.",
            raw=b'{"offline":true}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
            ),
        )

    original = import_document(
        kb_dir,
        make_pdf(tmp_path / "recognized.pdf"),
        context=ExecutionContext(recognition_ocr=ocr),
        scope=storage_scope(kb_dir, identity),
    )
    assert calls == [1, 2]
    reparsed = continue_recognition(
        kb_dir,
        preview_recognition(
            kb_dir,
            original.source_id,
            action="reparse_local",
            scope=storage_scope(kb_dir, identity),
        ),
        context=ExecutionContext(recognition_ocr=ocr),
        scope=storage_scope(kb_dir, identity),
    )
    assert reparsed.units[0].status == "recognition_retained"
    assert calls == [1, 2]
    preview = preview_recognition(
        kb_dir, original.source_id, action="downstream_only", scope=storage_scope(kb_dir, identity)
    )
    downstream = continue_recognition(kb_dir, preview, scope=storage_scope(kb_dir, identity))
    duplicate = continue_recognition(kb_dir, preview, scope=storage_scope(kb_dir, identity))
    assert downstream == duplicate
    assert downstream.units[0].status == "awaiting_model_configuration"
    assert downstream.units[0].target_revision_id == reparsed.units[0].target_revision_id
    assert calls == [1, 2]


def test_asset_collection_resumes_original_job_with_no_new_upload(kb_dir, tmp_path):
    from pydantic import SecretStr
    from recognition_cloud_fixtures import PaddleJobs

    from ultrakb.application.recognition_actions import continue_recognition, preview_recognition

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    with PaddleJobs(broken_download_once=True) as server:
        apply_kb_config_patch(
            kb_dir,
            KbConfigPatchRequest(
                kb="test",
                config={
                    "ocr": {
                        "mode": "auto",
                        "backend": "cloud_full",
                        "endpoint": server.url + "/jobs",
                    }
                },
                ocr_api_key=SecretStr("offline-ocr-key"),
            ),
        )
        original = import_document(
            kb_dir,
            make_pdf(tmp_path / "asset.pdf", pages=("Private fixed original page 1",)),
            scope=storage_scope(kb_dir, identity),
        )
        assert original.units[0].status == "paused_required_body_gap"
        preview = preview_recognition(
            kb_dir,
            original.source_id,
            action="collect_assets",
            scope=storage_scope(kb_dir, identity),
        )
        collected = continue_recognition(kb_dir, preview, scope=storage_scope(kb_dir, identity))
        assert collected.units[0].status == "recognition_retained"
        assert sum(method == "POST" for method, *_ in server.requests) == 1


def test_duplicate_continue_after_precheck_cannot_stop_an_active_recovery(
    kb_dir, tmp_path, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, get_ident

    from ultrakb.application.recognition_actions import continue_recognition, preview_recognition
    from ultrakb.application.recognition_batch import batch_member, import_batch
    from ultrakb.recognition.store import RecognitionBusy, RecognitionStore

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    original = import_document(
        kb_dir, make_pdf(tmp_path / "scan.pdf"), scope=storage_scope(kb_dir, identity)
    )
    apply_kb_config_patch(kb_dir, KbConfigPatchRequest(kb="test", config={"ocr": {"mode": "auto"}}))
    preview = preview_recognition(kb_dir, original.source_id, scope=storage_scope(kb_dir, identity))

    class Ocr:
        profile = GenerationProfile(
            backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
        )

        def __init__(self, *, initial=False):
            self.initial = initial

        def __call__(self, image, attempt):
            if self.initial and attempt.page == 2:
                raise OSError("injected missing second page")
            return OcrOutput(
                text="Verified pressure is 17 kPa. Never reverse the leads.",
                raw=b'{"fixture":true}',
                profile=self.profile,
            )

    freeze, interrupted = RecognitionStore.freeze, []

    def fail_freeze(self, frozen, owner):
        interrupted.append(frozen.request_id)
        raise OSError("injected freeze failure")

    monkeypatch.setattr(RecognitionStore, "freeze", fail_freeze)
    with pytest.raises(OSError, match="injected freeze failure"):
        continue_recognition(
            kb_dir,
            preview,
            context=ExecutionContext(recognition_ocr=Ocr(initial=True)),
            scope=storage_scope(kb_dir, identity),
        )
    checked, release_duplicate, owner_ready, release_owner = (Event() for _ in range(4))
    duplicate_thread, outcome = [], RecognitionStore.outcome

    def pause_outcome(self, *args):
        saved = outcome(self, *args)
        if duplicate_thread == [get_ident()]:
            checked.set()
            assert release_duplicate.wait(20), "Duplicate precheck barrier timed out"
        return saved

    def pause_freeze(self, frozen, owner):
        if frozen.request_id == interrupted[0]:
            owner_ready.set()
            assert release_owner.wait(20), "Recovery freeze barrier timed out"
        return freeze(self, frozen, owner)

    def invoke(batched):
        if not batched:
            duplicate_thread.append(get_ident())
        context = ExecutionContext(recognition_ocr=Ocr())
        with (
            import_batch(kb_dir, context) if batched else nullcontext(),
            batch_member(kb_dir, context),
        ):
            return continue_recognition(
                kb_dir, preview, context=context, scope=storage_scope(kb_dir, identity)
            )

    monkeypatch.setattr(RecognitionStore, "outcome", pause_outcome)
    monkeypatch.setattr(RecognitionStore, "freeze", pause_freeze)
    with ThreadPoolExecutor(max_workers=2) as pool:
        duplicate = pool.submit(invoke, False)
        try:
            assert checked.wait(20)
            recovery = pool.submit(invoke, True)
            assert owner_ready.wait(20)
            release_duplicate.set()
            with pytest.raises(RecognitionBusy):
                duplicate.result(20)
            with open_database(kb_dir, read_only=True) as db:
                assert db.connection.execute(
                    "SELECT count(*) FROM ukb_recognition_request_claims a "
                    "JOIN ukb_recognition_scopes s ON s.scope_id=a.scope_id "
                    "WHERE a.request_id=? AND s.state='active'",
                    (interrupted[0],),
                ).fetchone() == (1,)
                assert (
                    db.connection.execute(
                        "SELECT 1 FROM ukb_recognition_checkpoints c JOIN ukb_blob_refs r "
                        "ON r.digest=c.result_digest AND r.owner_kind='recognition-public-result' "
                        "WHERE c.request_id=? AND c.page=2",
                        (interrupted[0],),
                    ).fetchone()
                    is None
                )
        finally:
            release_duplicate.set()
            release_owner.set()
        assert recovery.result(20).units[0].status == "awaiting_model_configuration"
    assert read_result(kb_dir, identity, interrupted[0]).gate == "ready"
