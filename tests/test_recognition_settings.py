"""Shared settings keep OCR/vision independent, paired and secret-free."""

import pytest
from pydantic import SecretStr

from ultrakb.application.settings import (
    apply_global_config_patch,
    apply_kb_config_patch,
    read_kb_config,
)
from ultrakb.application.settings_data import GlobalConfigPatchRequest, KbConfigPatchRequest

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


def test_first_partial_role_override_retains_inherited_policy_and_can_revert(kb_dir):
    apply_global_config_patch(
        GlobalConfigPatchRequest(
            config={
                "ocr": {
                    "profile": "frozen-custom-profile",
                    "discovered_attachments": "allowed",
                    "limits": {"max_ocr_calls": 0, "max_pages": 3},
                },
                "vision": {"max_calls": 0, "max_output_tokens": 1929},
            }
        )
    )
    assert read_kb_config(kb_dir).sources["ocr"] == "global"
    apply_kb_config_patch(
        kb_dir,
        KbConfigPatchRequest(
            kb=kb_dir.name,
            config={
                "ocr": {"mode": "auto", "limits": {"max_pages": 2}},
                "vision": {"model": "custom/pixels"},
            },
        ),
    )
    saved = read_kb_config(kb_dir)
    assert saved.ocr.limits.max_pages == 2 and saved.ocr.limits.max_ocr_calls == 0
    assert saved.ocr.profile == "frozen-custom-profile"
    assert saved.ocr.discovered_attachments == "allowed"
    assert saved.vision.model == "custom/pixels"
    assert saved.vision.max_calls == 0 and saved.vision.max_output_tokens == 1929
    apply_kb_config_patch(
        kb_dir, KbConfigPatchRequest(kb=kb_dir.name, config={"ocr": None, "vision": None})
    )
    reverted = read_kb_config(kb_dir)
    assert reverted.sources["ocr"] == reverted.sources["vision"] == "global"
    assert reverted.ocr.mode == "off" and reverted.ocr.limits.max_pages == 3
    assert reverted.ocr.limits.max_ocr_calls == reverted.vision.max_calls == 0
