"""Recognition's public interface owns fixed inputs, completeness and visibility."""

import pytest
from recognition_fixtures import make_pdf

from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.database import create_database

pytestmark = pytest.mark.integration


def admitted(tmp_path, kind="scan", **options):
    root = tmp_path / "kb"
    identity = create_database(root)
    catalog = CatalogStore(root, identity)
    original = make_pdf(tmp_path / "manual.pdf", kind, **options)
    revision = catalog.admit(original, source_key="manual")
    return root, identity, catalog, revision


def test_disabled_ocr_keeps_scan_original_and_freezes_required_gaps_without_a_target(tmp_path):
    from ultrakb.recognition import prepare_pdf, project_result, read_result

    root, identity, catalog, revision = admitted(tmp_path)
    result = prepare_pdf(root, identity, revision.revision_id, operation_id="import-one")
    frozen = read_result(root, identity, result.request_id)
    projection = project_result(frozen)
    assert frozen.classification == "scan_only"
    assert frozen.gate == "paused_required_body_gap"
    assert [page.page for page in frozen.pages] == [1, 2]
    assert [(gap.page, gap.status) for gap in frozen.gaps] == [
        (1, "not_attempted"),
        (2, "not_attempted"),
    ]
    assert projection.text == ""
    assert catalog.unit_for_source(revision.source_id, key="body") is None
    assert catalog.read_original(revision.revision_id).startswith(b"%PDF-")
    assert prepare_pdf(root, identity, revision.revision_id, operation_id="import-one") == result


def test_v2_predecessor_is_read_only_until_explicit_upgrade_and_keeps_original_ids(tmp_path):
    import json
    import sqlite3

    from ultrakb.storage.database import (
        StorageFormatError,
        _preserve_wal,
        database_path,
        open_database,
    )
    from ultrakb.storage.upgrade import upgrade_database

    root, identity, catalog, revision = admitted(tmp_path, "native")
    connection = sqlite3.connect(database_path(root))
    _preserve_wal(connection)
    connection.execute("PRAGMA foreign_keys = OFF")
    recognition_tables = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND "
        "(name LIKE 'ukb_recognition_%' "
        "OR name IN ('ukb_processing_recognition','ukb_user_rounds',"
        "'ukb_ingest_diagnostics','ukb_deferred_pages'))"
    ).fetchall()
    for (name,) in recognition_tables:
        connection.execute(f"DROP TABLE {name}")
    connection.execute(
        "UPDATE ukb_meta SET schema_version=39, minimum_writer_version=1, required_capabilities=?",
        (json.dumps(["cas-v1", "condb-tree-scope-v2", "independent-commits-v1"]),),
    )
    connection.execute("UPDATE ukb_schema_versions SET version=39 WHERE component='ultrakb'")
    connection.commit()
    connection.close()
    assert catalog.read_original(revision.revision_id).startswith(b"%PDF-")
    with pytest.raises(StorageFormatError):
        with open_database(root):
            pass
    assert upgrade_database(root) == identity
    assert catalog.revision(revision.revision_id) == revision
    assert upgrade_database(root) == identity


def test_active_batch_hides_new_results_but_keeps_an_old_fixed_result_readable(tmp_path):
    from ultrakb.recognition import RecognitionBusy, prepare_pdf, read_result
    from ultrakb.recognition.store import RecognitionStore

    root, identity, _, revision = admitted(tmp_path, "native")
    old = prepare_pdf(root, identity, revision.revision_id, operation_id="old-round")
    store = RecognitionStore(root, identity)
    with store.scope("batch-two") as owner:
        new = prepare_pdf(
            root, identity, revision.revision_id, operation_id="new-round", owner=owner
        )
        with pytest.raises(RecognitionBusy):
            read_result(root, identity, new.request_id)
        assert read_result(root, identity, old.request_id).gate == "ready"
        assert read_result(root, identity, new.request_id, owner=owner).gate == "ready"
    assert read_result(root, identity, new.request_id).gate == "ready"


def test_application_retains_frozen_processing_and_atomically_binds_one_target(tmp_path):
    from ultrakb.application.recognition import retain_recognition
    from ultrakb.recognition import prepare_pdf
    from ultrakb.recognition.store import RecognitionStore

    root, identity, catalog, revision = admitted(tmp_path)
    with RecognitionStore(root, identity).scope("user-round") as owner:
        result = prepare_pdf(
            root, identity, revision.revision_id, operation_id="one-target", owner=owner
        )
        target = retain_recognition(root, identity, result, owner=owner, doc_name="manual")
        again = retain_recognition(root, identity, result, owner=owner, doc_name="manual")
        assert target == again
        assert target.generation == 1
    processing = catalog.processing(target.processing_id)
    assert processing.source_kind == "pages"
    assert catalog.read_processed(processing.processing_id, "recognition.manifest.json")
    assert catalog.unit_for_source(revision.source_id, key="body") == target


def test_public_manifest_does_not_expose_a_processing_created_in_an_active_recovery(tmp_path):
    from contextvars import Context

    from ultrakb.application.recognition import retain_recognition
    from ultrakb.recognition import RecognitionBusy, prepare_pdf, read_result
    from ultrakb.recognition.store import RecognitionStore

    root, identity, catalog, revision = admitted(tmp_path, "native")
    operation_id = "frozen-without-processing"
    fixed = prepare_pdf(root, identity, revision.revision_id, operation_id=operation_id)
    store = RecognitionStore(root, identity)
    with store.scope("create-processing") as owner:
        recovered = prepare_pdf(
            root, identity, revision.revision_id, operation_id=operation_id, owner=owner
        )
        target = retain_recognition(root, identity, recovered, owner=owner, doc_name="manual")
        assert Context().run(read_result, root, identity, fixed.request_id).gate == "ready"
        with pytest.raises(RecognitionBusy):
            Context().run(catalog.processing, target.processing_id)
    public = catalog.processing(target.processing_id)
    with store.scope("create-processing", resume=True):
        assert Context().run(catalog.processing, target.processing_id) == public


def test_explicit_new_round_ignores_parent_deadline_and_replays_one_budget(tmp_path):
    import time

    from ultrakb.recognition import RecognitionBusy
    from ultrakb.storage.execution_store import ExecutionStore

    root, identity, _, _ = admitted(tmp_path)
    executions = ExecutionStore(root, identity)
    parent = executions.begin(
        "model_task",
        fingerprint="same-roles",
        max_calls=1,
        deadline_at=time.time() - 1,
        application_task_id="a" * 32,
    )
    executions.finish(parent.execution_id, state="failed", work_settled=True)
    new = executions.begin(
        "model_task",
        fingerprint="same-roles",
        max_calls=1,
        deadline_at=time.time() + 60,
        parent_application_task_id="a" * 32,
        budget_route="new_user_round",
        operation_id="explicit-continue",
        action="continue_gaps",
    )
    assert new.model_budget_id != parent.model_budget_id
    assert executions.budget(new.model_budget_id).deadline_at > time.time()
    with pytest.raises(RecognitionBusy):
        executions.begin(
            "model_task",
            fingerprint="same-roles",
            max_calls=1,
            budget_route="new_user_round",
            operation_id="explicit-continue",
            action="continue_gaps",
        )
    executions.finish(new.execution_id, state="failed", work_settled=True)
    again = executions.begin(
        "model_task",
        fingerprint="same-roles",
        max_calls=1,
        deadline_at=time.time() + 600,
        parent_application_task_id="a" * 32,
        budget_route="new_user_round",
        operation_id="explicit-continue",
        action="continue_gaps",
    )
    assert again.model_budget_id == new.model_budget_id
    assert again.execution_id != new.execution_id
    with pytest.raises(ValueError):
        executions.begin(
            "model_task",
            fingerprint="same-roles",
            max_calls=1,
            budget_route="new_user_round",
            operation_id="explicit-continue",
            action="reprocess",
        )


def test_empty_ocr_is_a_body_gap_and_does_not_hide_successful_transcription(tmp_path):
    from ultrakb.recognition import RecognitionSettings, prepare_pdf, project_result, read_result
    from ultrakb.recognition.ocr import GenerationProfile, OcrOutput

    root, identity, _, revision = admitted(tmp_path)
    calls = []

    def ocr(image, attempt):
        calls.append(image.digest)
        return OcrOutput(
            text="Pump AX17 operates at 10 kPa." if len(calls) == 1 else "",
            raw=b'{"actual":"offline OCR boundary response"}',
            profile=GenerationProfile(
                backend="local_light",
                engine="contract-fixture",
                engine_version="1",
                artifacts={"fixture": "a" * 64},
                languages=("en", "zh"),
            ),
        )

    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="ocr-round",
        ocr=ocr,
        settings=RecognitionSettings(ocr="auto", max_ocr_calls=2, max_seconds=30.0),
    )
    frozen = read_result(root, identity, result.request_id)
    assert len(calls) == 2
    assert frozen.classification == "scan_only"
    assert frozen.gate == "paused_required_body_gap"
    assert [(g.page, g.status) for g in frozen.gaps] == [(2, "unverified")]
    assert "10 kPa" in project_result(frozen).text


def test_a_new_completion_only_fills_missing_pages_and_does_not_change_old_result(tmp_path):
    from ultrakb.recognition import RecognitionSettings, prepare_pdf, read_result
    from ultrakb.recognition.ocr import GenerationProfile, OcrOutput

    root, identity, _, revision = admitted(tmp_path)
    calls = []
    profile = GenerationProfile(
        backend="local_light",
        engine="contract-fixture",
        artifacts={"fixture": "a" * 64},
    )

    def ocr(image, attempt):
        calls.append(attempt.page)
        if len(calls) == 2:
            raise RuntimeError("Interrupted OCR page")
        return OcrOutput(
            text="Verified body on physical page " + str(attempt.page),
            raw=b'{"offline":true}',
            profile=profile,
        )

    settings = RecognitionSettings(ocr="auto", max_ocr_calls=2, max_seconds=30.0)
    old = prepare_pdf(
        root, identity, revision.revision_id, operation_id="first", settings=settings, ocr=ocr
    )
    before = read_result(root, identity, old.request_id)
    assert before.gate == "paused_required_body_gap"
    new = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="complete",
        settings=settings,
        ocr=ocr,
        previous_request_id=old.request_id,
    )
    assert calls == [1, 2, 2]
    assert read_result(root, identity, new.request_id).gate == "ready"
    assert read_result(root, identity, old.request_id) == before


def test_public_scan_import_retains_recognition_before_missing_main_model(kb_dir, tmp_path):
    from ultrakb.application.documents import import_document
    from ultrakb.application.views import storage_scope
    from ultrakb.config import load_config, save_config
    from ultrakb.storage.database import open_database

    cfg_path = kb_dir / ".ultrakb/config.yaml"
    save_config(cfg_path, {**load_config(cfg_path), "validation_mode": "strict"})
    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    result = import_document(
        kb_dir, make_pdf(tmp_path / "original-scan.pdf"), scope=storage_scope(kb_dir, identity)
    )
    assert result.source_revision_id is not None
    assert result.units, result
    [unit] = result.units
    assert unit.status == "paused_required_body_gap"
    target = CatalogStore(kb_dir, identity).unit(unit.unit_id)
    marker = CatalogStore(kb_dir, identity).read_processed(
        target.processing_id, "recognition.manifest.json"
    )
    assert b'"scan_only"' in marker
