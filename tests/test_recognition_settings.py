"""Shared settings keep OCR/vision independent, paired and secret-free."""

import pytest
from pydantic import SecretStr

from ultrakb.application.settings import apply_kb_config_patch, read_kb_config
from ultrakb.application.settings_data import KbConfigPatchRequest

pytestmark = pytest.mark.integration


def test_changing_ocr_endpoint_cannot_rebind_its_old_key_or_borrow_main_key(kb_dir):
    apply_kb_config_patch(
        kb_dir,
        KbConfigPatchRequest(
            kb="test",
            config={
                "ocr": {
                    "mode": "auto",
                    "backend": "cloud_full",
                    "endpoint": "https://ocr.example/a/jobs",
                }
            },
            ocr_api_key=SecretStr("ocr-key-for-a"),
            api_key=SecretStr("main-key"),
        ),
    )
    first = read_kb_config(kb_dir)
    assert first.ocr_has_key is True
    assert "ocr-key-for-a" not in first.model_dump_json()
    assert "main-key" not in first.model_dump_json()
    apply_kb_config_patch(
        kb_dir,
        KbConfigPatchRequest(
            kb="test",
            config={"ocr": {"endpoint": "https://ocr.example/b/jobs"}},
        ),
    )
    assert read_kb_config(kb_dir).ocr_has_key is False
    apply_kb_config_patch(
        kb_dir,
        KbConfigPatchRequest(
            kb="test",
            ocr_api_key=SecretStr("ocr-key-for-b"),
        ),
    )
    assert read_kb_config(kb_dir).ocr_has_key is True
