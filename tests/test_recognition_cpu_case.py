"""Real installed CPU case recovery through the public recognition boundary."""

import json
import os
from pathlib import Path

import pytest
from recognition_fixtures import make_pdf

from ultrakb.recognition import RecognitionSettings, prepare_pdf, project_result, read_result
from ultrakb.recognition.local import LocalOCR
from ultrakb.recognition.ocr import OcrOutput
from ultrakb.recognition.store import RecognitionStore
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.database import create_database

pytestmark = [pytest.mark.integration, pytest.mark.native]


def _adapter():
    profile = os.environ.get("ULTRAKB_TEST_CPU_PROFILE")
    if not profile:
        pytest.skip("Explicit installed CPU profile required; this test never downloads it")
    return LocalOCR(Path(profile))


def _settings():
    return RecognitionSettings(
        ocr="auto",
        max_pages=1,
        max_bytes=65536,
        max_pixels=1_500_000,
        max_ocr_calls=1,
        max_vision_calls=0,
        max_cloud_requests=0,
        max_download_bytes=0,
        max_seconds=40.0,
    )


def test_new_cpu_case_recovery_preserves_model_text_and_historical_generation(tmp_path):
    adapter = _adapter()
    fixture = Path(__file__).parent / "fixtures/pdf-case-calibration.pdf"
    truth = json.loads(fixture.with_suffix(".json").read_text())
    root = tmp_path / "kb"
    identity = create_database(root)
    catalog = CatalogStore(root, identity)
    revision = catalog.admit(fixture, source_key="case-regression")
    settings = _settings()
    calls = []

    def current(image, attempt):
        calls.append(image.digest)
        return adapter(image, attempt)

    current.profile = adapter.profile
    result = prepare_pdf(
        root, identity, revision.revision_id, operation_id="current", settings=settings, ocr=current
    )
    frozen = read_result(root, identity, result.request_id)
    assert frozen.gate == "ready", frozen.gaps
    assert " ".join(project_result(frozen).pages[0].split()) == " ".join(truth["truth"].split())
    store = RecognitionStore(root, identity)
    captures = [
        json.loads(store.read_asset(result.request_id, asset.digest))
        for asset in frozen.assets
        if asset.media_type == "application/octet-stream"
    ]
    actual = next(value for value in captures if value.get("transport") == "local_worker")
    assert actual["model_text"] == truth["baseline_model_text"]
    assert actual["text"].count("VW93") == 2
    assert sum(len(line["character_case"]["changes"]) for line in actual["lines"]) == 2

    old_profile = adapter.profile.model_copy(
        update={
            "parameters": truth["old_parameters"],
            "artifacts": {
                **adapter.manifest["artifacts"],
                **{
                    "application/" + name: value
                    for name, value in truth["old_application_artifacts"].items()
                },
            },
        }
    )

    def previous(image, attempt):
        return OcrOutput(
            text=truth["baseline_model_text"],
            raw=json.dumps(
                {"fixture": "retained old CPU text", "text": truth["baseline_model_text"]}
            ).encode(),
            profile=old_profile,
        )

    previous.profile = old_profile
    old = prepare_pdf(
        root, identity, revision.revision_id, operation_id="old", settings=settings, ocr=previous
    )
    historical = read_result(root, identity, old.request_id)
    assert project_result(historical).pages[0] == truth["baseline_model_text"]
    repeated = prepare_pdf(
        root, identity, revision.revision_id, operation_id="repeat", settings=settings, ocr=current
    )
    assert (
        project_result(read_result(root, identity, repeated.request_id)).pages
        == project_result(frozen).pages
    )
    assert len(calls) == 1
    assert read_result(root, identity, old.request_id) == historical
    assert catalog.read_original(revision.revision_id) == fixture.read_bytes()


def test_new_cpu_case_recovery_preserves_genuine_lowercase_w(tmp_path):
    adapter = _adapter()
    original = make_pdf(
        tmp_path / "lowercase.pdf",
        pages=("Brew a warm stew while the window is open.\nThe code AMw82 must stay lower case.",),
    )
    root = tmp_path / "kb"
    identity = create_database(root)
    revision = CatalogStore(root, identity).admit(original, source_key="lowercase")
    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="lowercase",
        settings=_settings(),
        ocr=adapter,
    )
    frozen = read_result(root, identity, result.request_id)
    assert frozen.gate == "ready", frozen.gaps
    text = project_result(frozen).pages[0]
    for literal in ("warm", "stew", "while", "window", "AMw82"):
        assert literal in text


def test_new_cpu_case_recovery_preserves_lowercase_at_larger_font_size(tmp_path):
    adapter = _adapter()
    fixture = Path(__file__).parent / "fixtures/pdf-mixed-case-calibration.pdf"
    truth = json.loads(fixture.with_suffix(".json").read_text())
    root = tmp_path / "kb"
    identity = create_database(root)
    catalog = CatalogStore(root, identity)
    revision = catalog.admit(fixture, source_key="mixed-size-lowercase")
    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="mixed-size-lowercase",
        settings=_settings(),
        ocr=adapter,
    )
    frozen = read_result(root, identity, result.request_id)
    store = RecognitionStore(root, identity)
    captures = [
        json.loads(store.read_asset(result.request_id, asset.digest))
        for asset in frozen.assets
        if asset.media_type == "application/octet-stream"
    ]
    actual = next(value for value in captures if value.get("transport") == "local_worker")
    assert actual["model_text"] == truth["baseline_model_text"]
    assert frozen.gate == "ready", frozen.gaps
    assert " ".join(project_result(frozen).pages[0].split()) == " ".join(truth["truth"].split())
    assert catalog.read_original(revision.revision_id) == fixture.read_bytes()
