"""Actual SDK HTTP pixels are confined to independently configured vision roles."""

import json

import pytest
from recognition_fixtures import make_pdf
from stream_transport import StreamTransport

from ultrakb.config import LlmCredentialBundle
from ultrakb.llm_execution import CompletionExecutor, ModelCallPolicy, ModelRequest, RoleBindings
from ultrakb.recognition import RecognitionSettings, prepare_pdf, read_result
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.database import create_database

pytestmark = pytest.mark.integration


def test_expiry_before_optional_vision_still_freezes_verified_ocr(tmp_path, monkeypatch):
    import time

    from test_pdf_recognition_workflow import admitted

    from ultrakb.recognition.ocr import GenerationProfile, OcrOutput
    from ultrakb.recognition.runtime import RecognitionRuntime
    from ultrakb.recognition.vision import VisionDescriber

    root, identity, _, revision = admitted(tmp_path, pages=["Pressure is 17 kPa."])
    retain = RecognitionRuntime.retain

    def expire_after_retention(self, *args):
        result = retain(self, *args)
        self.deadline = time.time() - 1
        return result

    def ocr(image, attempt):
        return OcrOutput(
            text="Pressure is 17 kPa. Never reverse the leads.",
            raw=b'{"complete":true}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
            ),
        )

    monkeypatch.setattr(RecognitionRuntime, "retain", expire_after_retention)
    with StreamTransport([]) as service:
        executor = CompletionExecutor(
            RoleBindings(
                None,
                LlmCredentialBundle(),
                vision_model="deepseek/deepseek-flash",
                vision_bundle=LlmCredentialBundle(api_key="vision", base_url=service.url),
                vision_verified=True,
            ),
            ModelCallPolicy(max_calls=1, retries=0),
        )
        result = prepare_pdf(
            root,
            identity,
            revision.revision_id,
            operation_id="expired-before-vision",
            settings=RecognitionSettings(ocr="auto", vision=True),
            ocr=ocr,
            vision=VisionDescriber(executor),
        )
        frozen = read_result(root, identity, result.request_id)
        assert frozen.gate in {"ready", "ready_with_gaps"}
        assert "17 kPa" in frozen.evidence[0].text
        assert service.requests == []


def test_foreign_active_visual_content_is_not_reused_before_the_batch_closes(tmp_path):
    from contextvars import Context

    from test_pdf_recognition_workflow import admitted

    from ultrakb.recognition.store import RecognitionStore
    from ultrakb.recognition.vision import VisionDescriber

    root, identity, _, revision = admitted(tmp_path, "diagram_raster")
    response = json.dumps(
        {
            "description": "A blue square connects to a red circle through a black line.",
            "objects": ["blue square", "red circle"],
            "relations": ["connected through a black line"],
            "contains_text": "no",
            "uncertainties": [],
        }
    )
    with StreamTransport([{"content": response}, {"content": response}]) as service:

        def describer():
            return VisionDescriber(
                CompletionExecutor(
                    RoleBindings(
                        None,
                        LlmCredentialBundle(),
                        vision_model="deepseek/deepseek-flash",
                        vision_bundle=LlmCredentialBundle(api_key="vision", base_url=service.url),
                        vision_verified=True,
                    ),
                    ModelCallPolicy(max_calls=1, retries=0),
                )
            )

        with RecognitionStore(root, identity).scope("active-batch") as owner:
            prepare_pdf(
                root,
                identity,
                revision.revision_id,
                operation_id="first-visual",
                owner=owner,
                settings=RecognitionSettings(vision=True),
                vision=describer(),
            )
            second = Context().run(
                prepare_pdf,
                root,
                identity,
                revision.revision_id,
                operation_id="foreign-visual",
                settings=RecognitionSettings(vision=True),
                vision=describer(),
            )
            assert read_result(root, identity, second.request_id).gate == "ready"
            assert len(service.requests) == 2


def test_optional_unready_vision_never_repeats_verified_whole_page_ocr(tmp_path):
    from ultrakb.recognition.ocr import GenerationProfile, OcrOutput

    root = tmp_path / "kb"
    identity = create_database(root)
    revision = CatalogStore(root, identity).admit(
        make_pdf(tmp_path / "scan.pdf", pages=["Pressure is 10 kPa. Do not exceed 25 C."]),
        source_key="scan",
    )
    calls = []

    def ocr(image, attempt):
        calls.append(image.scope)
        return OcrOutput(
            text="Pressure is 10 kPa. Do not exceed 25 C.",
            raw=b'{"fixture":true}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
            ),
        )

    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="optional-vision",
        settings=RecognitionSettings(ocr="auto", vision=True, max_ocr_calls=1),
        ocr=ocr,
    )
    frozen = read_result(root, identity, result.request_id)
    assert frozen.gate in {"ready", "ready_with_gaps"}, frozen.gaps
    assert calls == ["page"]
    assert frozen.figures[0].transcription == "Pressure is 10 kPa. Do not exceed 25 C."


@pytest.mark.parametrize("kind", ["diagram", "diagram_raster"])
@pytest.mark.parametrize("text_counterevidence", [False, True])
def test_independent_vision_sends_real_pixels_without_a_main_model_or_host_text(
    tmp_path, kind, text_counterevidence
):
    from ultrakb.recognition.ocr import GenerationProfile, OcrOutput
    from ultrakb.recognition.vision import VisionDescriber

    root = tmp_path / "kb"
    identity = create_database(root)
    source = make_pdf(tmp_path / "HOST_SECRET_999.pdf", kind)
    revision = CatalogStore(root, identity).admit(source, source_key="HOST_SECRET_999")
    response = json.dumps(
        {
            "description": "A blue square connects by a black line to a red circle.",
            "objects": ["blue square", "red circle", "black line"],
            "relations": ["the line joins the square and circle"],
            "contains_text": "no",
            "uncertainties": [],
        }
    )
    with StreamTransport([{"content": response}]) as service:
        bindings = RoleBindings(
            None,
            LlmCredentialBundle(),
            vision_model="deepseek/deepseek-flash",
            vision_bundle=LlmCredentialBundle(api_key="vision-only", base_url=service.url),
            vision_verified=True,
        )
        executor = CompletionExecutor(bindings, ModelCallPolicy(max_calls=1, retries=0))

        def partial_text(image, attempt):
            return OcrOutput(
                text="Visible warning: do not reverse polarity. A label is clipped.",
                raw=b'{"partial":true}',
                body_verified=False,
                structural_gaps=("clipped text",),
                profile=GenerationProfile(
                    backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
                ),
            )

        result = prepare_pdf(
            root,
            identity,
            revision.revision_id,
            operation_id="vision-only",
            settings=RecognitionSettings(
                ocr="auto" if text_counterevidence else "off",
                vision=True,
                max_vision_calls=1,
                max_seconds=20.0,
            ),
            ocr=partial_text if text_counterevidence else None,
            vision=VisionDescriber(executor, max_calls=1),
        )
        [sent] = service.requests
        encoded = json.dumps(sent)
        assert "data:image/png;base64," in encoded
        assert "HOST_SECRET_999" not in encoded
        assert isinstance(sent["messages"][-1]["content"], list)
        frozen = read_result(root, identity, result.request_id)
        assert any(
            e.kind == "visual_description" and "blue square" in e.text for e in frozen.evidence
        )
        assert frozen.gate == ("paused_required_body_gap" if text_counterevidence else "ready")
        assert executor.budget.snapshot()["reserved"] == {}
        assert executor.calls == 1
        if text_counterevidence:
            for number in range(2):
                result = prepare_pdf(
                    root,
                    identity,
                    revision.revision_id,
                    operation_id=f"continue-without-ocr-{number}",
                    previous_request_id=result.request_id,
                    settings=RecognitionSettings(vision=True, max_vision_calls=1, max_seconds=20.0),
                    vision=VisionDescriber(executor, max_calls=1),
                )
                frozen = read_result(root, identity, result.request_id)
                assert frozen.gate == "paused_required_body_gap"
                assert frozen.figures[0].has_text_candidate
            assert len(service.requests) == 1


@pytest.mark.parametrize("role", ["compile", "document_index", "answer", "knowledge_retrieval"])
def test_main_roles_reject_pixels_before_any_http(role):
    with StreamTransport([]) as service:
        executor = CompletionExecutor(
            RoleBindings(
                "openai/gpt-4o-mini",
                LlmCredentialBundle(api_key="main", base_url=service.url),
            )
        )
        with pytest.raises(ValueError, match="text-only"):
            executor.complete(
                role,
                ModelRequest(
                    [
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "image_url",
                                    "image_url": {
                                        "url": "data:image/png;base64,eA==",
                                    },
                                }
                            ],
                        }
                    ],
                    operation="main",
                    stage="guard",
                ),
            )
        assert service.requests == []


def test_application_saves_independent_vision_while_awaiting_main_configuration(kb_dir, tmp_path):
    from pydantic import SecretStr

    from ultrakb.application.documents import import_document
    from ultrakb.application.execution import ExecutionContext
    from ultrakb.application.settings import apply_kb_config_patch
    from ultrakb.application.settings_data import KbConfigPatchRequest
    from ultrakb.application.views import storage_scope
    from ultrakb.recognition_config import vision_connection_identity
    from ultrakb.storage.database import open_database

    response = json.dumps(
        {
            "description": "A blue square is linked to a red circle by a black line.",
            "objects": ["blue square", "red circle"],
            "relations": ["linked by a black line"],
            "contains_text": "no",
            "uncertainties": [],
        }
    )
    with StreamTransport([{"content": response}]) as service:
        apply_kb_config_patch(
            kb_dir,
            KbConfigPatchRequest(
                kb="test",
                config={
                    "vision": {
                        "enabled": True,
                        "model": "deepseek/deepseek-flash",
                        "endpoint": service.url,
                        "verified_connection": vision_connection_identity(
                            "deepseek/deepseek-flash", service.url
                        ),
                        "max_calls": 1,
                    }
                },
                vision_api_key=SecretStr("vision-only"),
            ),
        )
        with open_database(kb_dir, read_only=True) as db:
            identity = db.identity
        context = ExecutionContext()
        result = import_document(
            kb_dir,
            make_pdf(tmp_path / "diagram.pdf", "diagram"),
            context=context,
            scope=storage_scope(kb_dir, identity),
        )
        [unit] = result.units
        assert unit.status == "awaiting_model_configuration", result.message
        assert len(service.requests) == 1
        assert service.requests[0]["model"] == "deepseek-flash"
        assert context.executor.budget.snapshot()["reserved"] == {}
        target = CatalogStore(kb_dir, identity).unit(unit.unit_id)
        marker = json.loads(
            CatalogStore(kb_dir, identity).read_processed(
                target.processing_id, "recognition.manifest.json"
            )
        )
        assert marker["gate"] == "ready"
        assert marker["evidence"][0]["kind"] == "visual_description"
