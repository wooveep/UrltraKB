"""The complete original inventory, not a success percentage, controls release."""

import json

import pytest
from recognition_fixtures import make_pdf
from stream_transport import StreamTransport

from ultrakb.application.documents import import_document
from ultrakb.application.execution import ExecutionContext
from ultrakb.application.settings import apply_kb_config_patch
from ultrakb.application.settings_data import KbConfigPatchRequest
from ultrakb.application.views import storage_scope
from ultrakb.recognition.ocr import GenerationProfile, OcrOutput
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.database import open_database

pytestmark = pytest.mark.integration


def test_297_verified_pages_out_of_300_send_zero_index_or_compile_requests(kb_dir, tmp_path):
    source = make_pdf(
        tmp_path / "three-hundred.pdf",
        pages=[
            f"Physical page {number:03d}. Calibration pressure is {number} kPa. Do not invert."
            for number in range(1, 301)
        ],
    )
    apply_kb_config_patch(
        kb_dir,
        KbConfigPatchRequest(
            kb="test",
            config={
                "ocr": {
                    "mode": "auto",
                    "limits": {"max_pages": 300, "max_ocr_calls": 300, "max_seconds": 120.0},
                }
            },
        ),
    )
    calls = []
    profile = GenerationProfile(
        backend="local_light",
        engine="offline-fault-fixture",
        artifacts={"fixture": "a" * 64},
    )

    def ocr(image, attempt):
        calls.append(attempt.page)
        if attempt.page >= 298:
            raise RuntimeError("Controlled necessary-body failure")
        return OcrOutput(
            text=f"Verified physical page {attempt.page}", raw=b'{"offline":true}', profile=profile
        )

    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    with StreamTransport([]) as main:
        from ultrakb.locks import atomic_write_text

        atomic_write_text(kb_dir / ".env", f"LLM_API_KEY=offline\nOPENAI_API_BASE={main.url}\n")
        result = import_document(
            kb_dir,
            source,
            context=ExecutionContext(recognition_ocr=ocr),
            scope=storage_scope(kb_dir, identity),
        )
        assert main.requests == []
    assert calls == list(range(1, 301))
    [unit] = result.units
    assert unit.status == "paused_required_body_gap", result.message
    catalog = CatalogStore(kb_dir, identity)
    target = catalog.unit(unit.unit_id)
    pages = json.loads(
        catalog.read_processed(
            target.processing_id, catalog.processing(target.processing_id).source_path
        )
    )
    assert len(pages) == 300
    assert sum(bool(page["content"]) for page in pages) == 297
    assert pages[296]["page"] == 297 and pages[299]["content"] == ""
    with open_database(kb_dir, read_only=True) as db:
        assert db.connection.execute("SELECT count(*) FROM ukb_index_revisions").fetchone() == (0,)
        assert db.connection.execute("SELECT count(*) FROM ukb_usage_requests").fetchone() == (0,)
