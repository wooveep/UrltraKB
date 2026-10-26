"""Optional real CPU engine evidence, independent of cloud credentials or traffic."""

import os
from pathlib import Path

import pytest
from recognition_fixtures import make_pdf

from ultrakb.recognition import RecognitionSettings, prepare_pdf, project_result, read_result
from ultrakb.recognition.local import LocalOCR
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
