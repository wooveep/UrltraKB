"""VLM OCR uses the shared import, budget and recognition recovery paths."""

from pathlib import Path

import httpx
import pymupdf
import pytest

from ultrakb.application.documents import import_document
from ultrakb.application.execution import ExecutionContext
from ultrakb.application.source_retry import retry_source
from ultrakb.config import load_config, save_config, update_parser_settings, update_validation_mode
from ultrakb.parsing import VlmOcrParser
from ultrakb.recognition import read_result
from ultrakb.storage.database import open_database
from ultrakb.storage.execution_store import ExecutionStore

pytestmark = pytest.mark.integration


def _scan(path: Path, pages: int, *, cover: bool = False) -> Path:
    with pymupdf.open() as document:
        if cover:
            document.new_page().insert_text(
                (70, 120), "Cover title for the scanned operations manual"
            )
        for index in range(pages):
            page = document.new_page()
            image = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 64, 64), False)
            image.clear_with(90 + 20 * index)
            page.insert_image(page.rect, pixmap=image)
        document.save(path)
    return path


def _select_vlm(kb_dir, *, enabled=True):
    update_parser_settings(
        "vlm_ocr",
        {"vlm_ocr": {"enabled": enabled, "endpoint": "http://127.0.0.1:18083"}},
        kb_dir=kb_dir,
    )


@pytest.fixture
def vlm_responses(monkeypatch):
    requests = []
    responses = []

    def respond(request):
        requests.append(request)
        return responses.pop(0)

    def client(_parser, timeout):
        return httpx.Client(timeout=timeout, transport=httpx.MockTransport(respond))

    monkeypatch.setattr(VlmOcrParser, "_client", client)
    monkeypatch.setattr("ultrakb.application.recognition.main_model_ready", lambda _context: False)
    return requests, responses


def _completion(content, *, finish_reason="stop"):
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": content}, "finish_reason": finish_reason}]},
    )


def _frozen(kb_dir, result):
    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    return read_result(kb_dir, identity, result.units[0].recovery_point)


@pytest.mark.parametrize("finish_reason", ["length", "content_filter", "tool_calls", None])
def test_nonterminal_vlm_output_does_not_satisfy_required_body(
    kb_dir, vlm_responses, finish_reason
):
    requests, responses = vlm_responses
    _select_vlm(kb_dir)
    responses.extend(
        (
            _completion("Verified manual page one."),
            _completion("A partial transcription from page two.", finish_reason=finish_reason),
        )
    )
    result = import_document(kb_dir, _scan(kb_dir / "incomplete.pdf", 2))
    frozen = _frozen(kb_dir, result)

    assert len(requests) == 2
    assert frozen.gate == "paused_required_body_gap"
    assert result.publication_id is None
    assert [item.page for item in frozen.evidence] == [1]
    assert [(gap.page, gap.status) for gap in frozen.gaps if gap.kind == "body"] == [
        (2, "unverified")
    ]
    from ultrakb.application.recognition_reading import recognition_snapshot

    saved = recognition_snapshot(kb_dir, frozen.request_id)
    assert [row["page"] for row in saved["checkpoints"]] == [1]
    [candidate] = saved["candidates"]
    assert candidate["page"] == 2 and "partial transcription" in candidate["text_preview"]


def test_vlm_stop_with_a_refusal_part_keeps_a_body_gap(kb_dir, vlm_responses):
    _, responses = vlm_responses
    _select_vlm(kb_dir)
    responses.append(
        _completion(
            [
                {"type": "text", "text": "Some text was delivered."},
                {"type": "refusal", "refusal": "The remaining text was omitted."},
            ]
        )
    )

    result = import_document(kb_dir, _scan(kb_dir / "omitted.pdf", 1))

    assert _frozen(kb_dir, result).gate == "paused_required_body_gap"
    assert result.publication_id is None


@pytest.mark.parametrize("stop_after_send", [False, True])
def test_vlm_page_sends_share_task_budget_and_check_stop(kb_dir, vlm_responses, stop_after_send):
    requests, responses = vlm_responses
    responses.extend(_completion(f"Verified body for scan {page}.") for page in range(3))
    config_path = kb_dir / ".ultrakb/config.yaml"
    save_config(config_path, load_config(config_path) | {"model_policy": {"max_calls": 1}})
    _select_vlm(kb_dir)
    context = ExecutionContext(cancelled=lambda: stop_after_send and bool(requests))

    result = import_document(kb_dir, _scan(kb_dir / "budget.pdf", 3), context=context)

    assert len(requests) == 1
    budget = ExecutionStore(kb_dir, context.storage_identity).budget(
        context.storage_execution.model_budget_id
    )
    assert budget.used == 1
    if stop_after_send:
        assert result.status == "stopped"
    else:
        assert _frozen(kb_dir, result).gate == "paused_required_body_gap"
    assert result.publication_id is None


def test_vlm_retains_success_and_only_retries_the_missing_page(kb_dir, vlm_responses):
    requests, responses = vlm_responses
    responses.extend(
        [
            _completion("First page recovered."),
            _completion("Second page ended early.", finish_reason="length"),
            _completion("Third page recovered."),
            _completion("Second page recovered."),
        ]
    )
    _select_vlm(kb_dir)

    initial = import_document(kb_dir, _scan(kb_dir / "partial.pdf", 3))
    frozen = _frozen(kb_dir, initial)
    assert frozen.gate == "paused_required_body_gap"
    assert [(item.page, item.text) for item in frozen.evidence] == [
        (1, "First page recovered."),
        (3, "Third page recovered."),
    ]
    assert initial.publication_id is None

    retried = retry_source(kb_dir, initial.source_id)

    assert len(requests) == 4
    assert retried.source_revision_id == initial.source_revision_id
    assert retried.units[0].target_revision_id != initial.units[0].target_revision_id
    assert [(item.page, item.text) for item in _frozen(kb_dir, retried).evidence] == [
        (1, "First page recovered."),
        (2, "Second page recovered."),
        (3, "Third page recovered."),
    ]


@pytest.mark.parametrize("recovery_succeeds", [True, False])
def test_unknown_vlm_send_requires_explicit_preview_and_only_consumes_it_once(
    kb_dir, vlm_responses, monkeypatch, recovery_succeeds
):
    from fastapi.testclient import TestClient

    from ultrakb.api import create_app
    from ultrakb.application.recognition_diagnostics import recognition_diagnostics

    requests, responses = vlm_responses
    responses.extend(
        (
            httpx.Response(503),
            _completion("Exactly one authorized recovery.")
            if recovery_succeeds
            else httpx.Response(503),
        )
    )
    _select_vlm(kb_dir)
    initial = import_document(kb_dir, _scan(kb_dir / "unknown.pdf", 1))
    assert _frozen(kb_dir, initial).gate == "paused_required_body_gap"

    ordinary = retry_source(kb_dir, initial.source_id)
    assert len(requests) == 1
    assert _frozen(kb_dir, ordinary).gate == "paused_required_body_gap"
    diagnostics = recognition_diagnostics(kb_dir, ordinary.units[0].recovery_point)
    assert diagnostics["cloud_state_counts"] == {"unknown": 1}
    assert "resubmit_unknown" in diagnostics["next_step"]["suggested_actions"]

    monkeypatch.setenv("ULTRAKB_KB_ROOT", str(kb_dir.parent))
    monkeypatch.setenv("ULTRAKB_API_TOKEN", "ocr-test-token")
    with TestClient(create_app(), headers={"Authorization": "Bearer ocr-test-token"}) as client:
        prepared = client.post(
            "/api/v1/recognition/preview",
            json={
                "kb": kb_dir.name,
                "source_id": initial.source_id,
                "action": "resubmit_unknown",
            },
        )
        assert prepared.status_code == 200, prepared.text
        preview = prepared.json()
        assert preview["vlm_resubmission"]["pages"] == [1]
        assert preview["vlm_resubmission"]["max_ocr_calls"] >= 1
        assert len(requests) == 1
        payload = {"kb": kb_dir.name, "preview": preview}
        result = client.post("/api/v1/recognition/continue", json=payload)
        repeated = client.post("/api/v1/recognition/continue", json=payload)
        assert result.status_code == repeated.status_code == 200, (result.text, repeated.text)
        receipt = result.json()["units"][0]["recovery_point"]
        saved = client.get(f"/api/v1/recognition/{receipt}", params={"kb": kb_dir.name})
        expected = "ready" if recovery_succeeds else "paused_required_body_gap"
        assert saved.json()["frozen"]["gate"] == expected
    assert len(requests) == 2
    assert result.json() == repeated.json()


def test_legacy_vlm_transcript_is_revalidated_before_downstream_or_reuse(kb_dir, vlm_responses):
    from ultrakb.application.diagnostics import read_source_diagnostics
    from ultrakb.application.recognition_actions import continue_recognition, preview_recognition
    from ultrakb.recognition.ocr import GenerationProfile, OcrOutput
    from ultrakb.storage.catalog_store import CatalogConflict

    config_path = kb_dir / ".ultrakb/config.yaml"
    save_config(
        config_path,
        load_config(config_path)
        | {
            "ocr": {"mode": "auto", "backend": "cloud_full", "endpoint": "http://127.0.0.1:18083"},
        },
    )

    def legacy(image, attempt):
        text = {1: "Existing verified page one.", 2: "Page two was cut short."}[attempt.page]
        response = _completion(text, finish_reason="stop" if attempt.page == 1 else "length")
        return OcrOutput(
            text,
            response.content,
            GenerationProfile(
                backend="cloud_full",
                engine="vlm_ocr",
                model="qwen-vl-ocr",
                endpoint="http://127.0.0.1:18083/v1/chat/completions",
                parameters={"adapter": "vlm-ocr-image-v1"},
            ),
        )

    initial = import_document(
        kb_dir, _scan(kb_dir / "legacy.pdf", 2), context=ExecutionContext(recognition_ocr=legacy)
    )
    assert _frozen(kb_dir, initial).gate == "ready"
    assert read_source_diagnostics(kb_dir, initial.source_id)["vlm_revalidation_pages"] == [2]
    with pytest.raises(CatalogConflict, match="unverified coverage"):
        continue_recognition(
            kb_dir, preview_recognition(kb_dir, initial.source_id, action="downstream_only")
        )

    requests, responses = vlm_responses
    responses.append(_completion("Verified replacement of page two."))
    _select_vlm(kb_dir)
    resumed = retry_source(kb_dir, initial.source_id)
    assert len(requests) == 1
    assert _frozen(kb_dir, resumed).gate == "ready"
    assert [item.text for item in _frozen(kb_dir, resumed).evidence] == [
        "Existing verified page one.",
        "Verified replacement of page two.",
    ]
    assert "vlm_revalidation_pages" not in read_source_diagnostics(kb_dir, initial.source_id)


def test_explicit_local_switch_recovers_unknown_vlm_page_without_another_remote_send(
    kb_dir, vlm_responses
):
    from ultrakb.application.recognition_actions import continue_recognition, preview_recognition
    from ultrakb.recognition.ocr import GenerationProfile, OcrOutput

    requests, responses = vlm_responses
    responses.append(httpx.Response(503))
    _select_vlm(kb_dir)
    first = import_document(kb_dir, _scan(kb_dir / "switch-ocr.pdf", 1))
    assert _frozen(kb_dir, first).gate == "paused_required_body_gap"

    config_path = kb_dir / ".ultrakb/config.yaml"
    save_config(
        config_path,
        load_config(config_path) | {"ocr": {"mode": "auto", "backend": "local_light"}},
    )

    def local(image, attempt):
        return OcrOutput(
            "Recovered on the local OCR route.",
            b'{"route": "fixture-local"}',
            GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"model": "a" * 64}
            ),
        )

    resumed = continue_recognition(
        kb_dir,
        preview_recognition(kb_dir, first.source_id, action="switch_route"),
        context=ExecutionContext(recognition_ocr=local),
    )
    assert len(requests) == 1
    assert _frozen(kb_dir, resumed).gate == "ready"
    assert [ev.text for ev in _frozen(kb_dir, resumed).evidence] == [
        "Recovered on the local OCR route."
    ]


def test_vlm_retry_after_enabling_provider_uses_same_original(kb_dir, vlm_responses):
    requests, responses = vlm_responses
    responses.append(_completion("Recovered from the original scan."))
    _select_vlm(kb_dir, enabled=False)
    initial = import_document(kb_dir, _scan(kb_dir / "retained.pdf", 1))
    assert initial.units[0].status == "retained_only"
    assert len(requests) == 0

    _select_vlm(kb_dir)
    retried = retry_source(kb_dir, initial.source_id)

    assert len(requests) == 1
    assert retried.source_revision_id == initial.source_revision_id
    assert _frozen(kb_dir, retried).gate == "ready"


def test_vlm_body_gap_stays_blocked_with_native_cover(kb_dir, vlm_responses):
    requests, responses = vlm_responses
    responses.extend([httpx.Response(503), httpx.Response(503)])
    _select_vlm(kb_dir)

    result = import_document(kb_dir, _scan(kb_dir / "covered.pdf", 1, cover=True))

    assert len(requests) == 1
    frozen = _frozen(kb_dir, result)
    assert frozen.classification == "unresolved"
    assert frozen.gate == "paused_required_body_gap"
    assert any(gap.page == 2 and gap.kind == "body" for gap in frozen.gaps)
    assert result.publication_id is None


def test_vlm_null_content_leaves_a_body_gap_in_strict_mode(kb_dir, vlm_responses):
    requests, responses = vlm_responses
    responses.append(_completion(None))
    _select_vlm(kb_dir)
    update_validation_mode("strict", kb_dir=kb_dir)

    result = import_document(kb_dir, _scan(kb_dir / "null.pdf", 1))

    assert len(requests) == 1
    frozen = _frozen(kb_dir, result)
    assert frozen.gate == "paused_required_body_gap"
    assert not frozen.evidence
    assert any(gap.kind == "body" and gap.status == "unverified" for gap in frozen.gaps)
