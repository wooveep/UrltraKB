"""Optional real CPU engine evidence, independent of cloud credentials or traffic."""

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


def test_installed_cpu_reads_clear_chinese_and_english_with_no_cloud_connection(tmp_path):
    supplied = os.environ.get("ULTRAKB_TEST_CPU_PROFILE")
    if not supplied:
        pytest.skip("Explicit installed CPU profile required; this test never downloads it")
    adapter = LocalOCR(Path(supplied))
    root = tmp_path / "kb"
    identity = create_database(root)
    revision = CatalogStore(root, identity).admit(
        make_pdf(tmp_path / "scan.pdf"), source_key="scan"
    )
    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="real-cpu",
        ocr=adapter,
        settings=RecognitionSettings(ocr="auto", max_ocr_calls=2, max_seconds=30.0),
    )
    frozen = read_result(root, identity, result.request_id)
    assert frozen.gate == "ready", frozen.gaps
    text = project_result(frozen).text
    assert "10 kPa" in text and "AX_17" in text and "Do not exceed 25 C" in text
    assert "设备编号甲十七，压力为十千帕。禁止超过二十五度。" in text
    assert {e.kind for e in frozen.evidence} == {"ocr_transcription"}


@pytest.mark.parametrize(
    "kind,word", [("table", "Pressure"), ("formula", "Force"), ("columns", "North")]
)
def test_installed_cpu_retains_candidates_without_claiming_verified_structure(tmp_path, kind, word):
    supplied = os.environ.get("ULTRAKB_TEST_CPU_PROFILE")
    if not supplied:
        pytest.skip("Explicit installed CPU profile required; this test never downloads it")
    root = tmp_path / "kb"
    identity = create_database(root)
    revision = CatalogStore(root, identity).admit(
        make_pdf(tmp_path / (kind + ".pdf"), kind), source_key=kind
    )
    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="real-cpu-" + kind,
        ocr=LocalOCR(Path(supplied)),
        settings=RecognitionSettings(ocr="auto", max_ocr_calls=2, max_seconds=30.0),
    )
    frozen = read_result(root, identity, result.request_id)
    assert frozen.gate == "paused_required_body_gap", frozen.gaps
    assert any(g.required and "structure" in g.reason for g in frozen.gaps)
    assert word in project_result(frozen).text
    assert frozen.assets and frozen.evidence


def test_installed_cpu_reads_a_clear_interface_screenshot_without_cloud(tmp_path):
    supplied = os.environ.get("ULTRAKB_TEST_CPU_PROFILE")
    if not supplied:
        pytest.skip("Explicit installed CPU profile required; this test never downloads it")
    root = tmp_path / "kb"
    identity = create_database(root)
    revision = CatalogStore(root, identity).admit(
        make_pdf(tmp_path / "screenshot.pdf", "screenshot"), source_key="screenshot"
    )
    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="real-cpu-screenshot",
        ocr=LocalOCR(Path(supplied)),
        settings=RecognitionSettings(ocr="auto", max_ocr_calls=2, max_seconds=30.0),
    )
    frozen = read_result(root, identity, result.request_id)
    assert frozen.gate == "ready", frozen.gaps
    assert len(frozen.pages) == 1
    text = "".join(project_result(frozen).text.split())
    for fact in (
        "Device AX17",
        "Pressure is 10 kPa",
        "Maximum temperature is 25 C",
        "Reverse mode is disabled",
    ):
        assert "".join(fact.split()) in text, (fact, text)


@pytest.mark.parametrize("split", ["calibration", "acceptance"])
def test_installed_cpu_does_not_turn_an_unreadable_scan_into_verified_body(tmp_path, split):
    supplied = os.environ.get("ULTRAKB_TEST_CPU_PROFILE")
    if not supplied:
        pytest.skip("Explicit installed CPU profile required; this test never downloads it")
    root = tmp_path / "kb"
    identity = create_database(root)
    catalog = CatalogStore(root, identity)
    revision = catalog.admit(
        make_pdf(tmp_path / "unreadable.pdf", "unreadable", split=split), source_key="unreadable"
    )
    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="real-cpu-unreadable",
        ocr=LocalOCR(Path(supplied)),
        settings=RecognitionSettings(ocr="auto", max_ocr_calls=2, max_seconds=30.0),
    )
    frozen = read_result(root, identity, result.request_id)
    assert frozen.gate == "paused_required_body_gap", frozen.gaps
    assert len(frozen.pages) == 1
    assert any(g.required and g.status == "unverified" for g in frozen.gaps)
    assert catalog.read_original(revision.revision_id).startswith(b"%PDF-")


def test_installed_cpu_recovers_word_spaces_without_reusing_old_spacing_result(tmp_path):
    supplied = os.environ.get("ULTRAKB_TEST_CPU_PROFILE")
    if not supplied:
        pytest.skip("Explicit installed CPU profile required; this test never downloads it")
    adapter = LocalOCR(Path(supplied))
    fixture = Path(__file__).parent / "fixtures/pdf-spacing-calibration.pdf"
    truth = json.loads(fixture.with_suffix(".json").read_text())["truth"]
    original = fixture.read_bytes()
    previous_text = (
        "The station ticket office opens at 07:45. Platform 6 serves\n"
        "the morning train. Keep the yellow lane clear. Do not cross\n"
        "thelockedbarrier.ReferenceNW61."
    )
    previous_profile = adapter.profile.model_copy(
        update={
            "parameters": {"device": "CPU", "threads": 1, "runtime": "1.23.2"},
            "artifacts": {
                name: value
                for name, value in adapter.profile.artifacts.items()
                if not name.startswith("application/")
            },
        }
    )

    def previous_generation(image, attempt):
        # External provider replay warms the historical content cache; no model runs.
        return OcrOutput(
            text=previous_text,
            raw=json.dumps({"fixture": "previous CPU generation", "text": previous_text}).encode(),
            profile=previous_profile,
        )

    previous_generation.profile = previous_profile
    root = tmp_path / "kb"
    identity = create_database(root)
    catalog = CatalogStore(root, identity)
    revision = catalog.admit(fixture, source_key="spacing")
    settings = RecognitionSettings(
        ocr="auto",
        max_pages=1,
        max_bytes=len(original),
        max_pixels=1_500_000,
        max_ocr_calls=1,
        max_vision_calls=0,
        max_cloud_requests=0,
        max_download_bytes=0,
        max_seconds=30.0,
    )
    previous = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="previous-spacing",
        ocr=previous_generation,
        settings=settings,
    )
    historical = read_result(root, identity, previous.request_id)
    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="new-spacing",
        ocr=adapter,
        settings=settings,
    )
    frozen = read_result(root, identity, result.request_id)
    assert frozen.gate == "ready", frozen.gaps
    assert " ".join(project_result(frozen).pages[0].split()) == truth
    store = RecognitionStore(root, identity)
    outputs = [
        json.loads(store.read_asset(result.request_id, asset.digest))
        for asset in frozen.assets
        if asset.media_type == "application/octet-stream"
    ]
    actual = next(value for value in outputs if value.get("transport") == "local_worker")
    assert actual["model_text"] == previous_text
    assert actual["text"] == project_result(frozen).pages[0]
    assert read_result(root, identity, previous.request_id) == historical
    assert project_result(historical).pages[0] == previous_text
    assert catalog.read_original(revision.revision_id) == original


def test_installed_cpu_preserves_number_and_unit_boundaries_from_a_clear_scan(tmp_path):
    supplied = os.environ.get("ULTRAKB_TEST_CPU_PROFILE")
    if not supplied:
        pytest.skip("Explicit installed CPU profile required; this test never downloads it")
    fixture = Path(__file__).parent / "fixtures/pdf-spacing-decimals.pdf"
    truth = json.loads(fixture.with_suffix(".json").read_text())
    original = fixture.read_bytes()
    root = tmp_path / "kb"
    identity = create_database(root)
    catalog = CatalogStore(root, identity)
    revision = catalog.admit(fixture, source_key="decimal-boundaries")
    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="decimal-boundaries",
        ocr=LocalOCR(Path(supplied)),
        settings=RecognitionSettings(
            ocr="auto",
            max_pages=1,
            max_bytes=len(original),
            max_pixels=1_500_000,
            max_ocr_calls=1,
            max_vision_calls=0,
            max_cloud_requests=0,
            max_download_bytes=0,
            max_seconds=30.0,
        ),
    )
    frozen = read_result(root, identity, result.request_id)
    assert frozen.gate == "ready", frozen.gaps
    text = project_result(frozen).pages[0]
    assert " ".join(text.split()) == truth["truth"]
    store = RecognitionStore(root, identity)
    outputs = [
        json.loads(store.read_asset(result.request_id, asset.digest))
        for asset in frozen.assets
        if asset.media_type == "application/octet-stream"
    ]
    actual = next(value for value in outputs if value.get("transport") == "local_worker")
    assert actual["model_text"] == truth["baseline_model_text"]
    assert actual["text"] == text
    assert catalog.read_original(revision.revision_id) == original
