"""Short PDF compilation keeps source types at the actual model boundary."""

import asyncio
import hashlib
import json
from dataclasses import asdict

import pytest
from recognition_fixtures import make_pdf
from stream_transport import StreamTransport

from ultrakb.application.documents import import_document
from ultrakb.application.execution import ExecutionContext
from ultrakb.application.views import published_scope
from ultrakb.config import save_config
from ultrakb.recognition.ocr import GenerationProfile, OcrOutput

pytestmark = pytest.mark.integration

BODY = "The measured pressure is 10 kPa. Do not vent the vessel."


def message_texts(request):
    for message in request["messages"]:
        content = message.get("content")
        if isinstance(content, str):
            yield content
        elif isinstance(content, list):
            for part in content:
                assert part["type"] == "text"
                yield part["text"]


def test_short_scan_summary_preserves_ocr_type_and_exact_source_characters(kb_dir, tmp_path):
    def ocr(image, attempt):
        return OcrOutput(
            text=BODY,
            raw=b'{"fixture":"external OCR provider"}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"model": "a" * 64}
            ),
        )

    save_config(
        kb_dir / ".ultrakb/config.yaml",
        {
            "model": "openai/gpt-4o-mini",
            "model_policy": {"max_calls": 6, "concurrency": 1, "retries": 0},
            "model_capacity": {"max_input_tokens": 65536, "tokenizer_model": "gpt-4o-mini"},
            "ocr": {"mode": "auto"},
            "vision": {"enabled": False},
        },
    )
    responses = [
        {"content": json.dumps({"description": "Pressure notice", "content": BODY})},
        {"content": json.dumps({"concepts": [], "entities": []})},
    ]
    original = make_pdf(tmp_path / "pressure.pdf", pages=[BODY])
    with StreamTransport(responses) as service:
        (kb_dir / ".env").write_text(
            "LLM_API_KEY=offline-typed-source-fixture\nOPENAI_API_BASE=" + service.url + "\n"
        )
        result = import_document(
            kb_dir,
            original,
            context=ExecutionContext(recognition_ocr=ocr),
            scope=published_scope(kb_dir),
        )
    (tmp_path / "import-result.json").write_text(json.dumps(asdict(result), ensure_ascii=False))
    assert result.status == "added", (result.message, result.units)
    assert len(service.requests) == 2
    messages = list(message_texts(service.requests[0]))
    catalog = next(text for text in messages if text.startswith("Original excerpt catalog:\n"))
    [source] = json.loads(catalog.split("\n", 1)[1])["sources"]
    types = source.get("evidence_types", [])
    assert [item["kind"] for item in types] == ["ocr_transcription"], messages
    [transcription] = types
    assert transcription["page"] == 1
    assert transcription["precision"] == "page"
    assert transcription["span"] == [0, len(BODY)]
    assert source["sha256"] == hashlib.sha256(BODY.encode()).hexdigest()


@pytest.mark.asyncio
async def test_short_source_markdown_question_keeps_transcription_type(kb_dir, tmp_path):
    from ultrakb.application.conversations import ask_question

    def ocr(image, attempt):
        return OcrOutput(
            text=BODY,
            raw=b'{"fixture":"external OCR provider"}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"model": "a" * 64}
            ),
        )

    save_config(
        kb_dir / ".ultrakb/config.yaml",
        {
            "model": "openai/gpt-4o-mini",
            "model_policy": {"max_calls": 6, "concurrency": 1, "retries": 0},
            "model_capacity": {"max_input_tokens": 65536, "tokenizer_model": "gpt-4o-mini"},
            "ocr": {"mode": "auto"},
            "vision": {"enabled": False},
        },
    )
    original = make_pdf(tmp_path / "pressure.pdf", pages=[BODY])
    responses = [
        {"content": json.dumps({"description": "Pressure notice", "content": BODY})},
        {"content": json.dumps({"concepts": [], "entities": []})},
    ]
    with StreamTransport(responses) as service:
        (kb_dir / ".env").write_text(
            "LLM_API_KEY=offline-typed-source-fixture\nOPENAI_API_BASE=" + service.url + "\n"
        )
        imported = await asyncio.to_thread(
            import_document,
            kb_dir,
            original,
            context=ExecutionContext(recognition_ocr=ocr),
            scope=published_scope(kb_dir),
        )
    assert imported.status == "added", imported
    [unit] = imported.units
    responses = [
        {
            "tool_calls": [
                {
                    "index": 0,
                    "id": "read-short-original",
                    "type": "function",
                    "function": {
                        "name": "read_file",
                        "arguments": json.dumps({"path": f"sources/{unit.doc_name}.md"}),
                    },
                }
            ]
        },
        {"content": BODY},
    ]
    with StreamTransport(responses) as service:
        (kb_dir / ".env").write_text(
            "LLM_API_KEY=offline-typed-question-fixture\nOPENAI_API_BASE=" + service.url + "\n"
        )
        answer = await ask_question(
            kb_dir, "Read the retained pressure notice.", scope=published_scope(kb_dir)
        )
    assert answer.status == "completed"
    [tool] = [m for m in service.requests[-1]["messages"] if m["role"] == "tool"]
    metadata = json.loads(tool["content"].split("Reading metadata: ", 1)[1].split("\n", 1)[0])
    [transcription] = metadata.get("evidence_types", [])
    assert transcription["kind"] == "ocr_transcription"
    assert transcription["page"] == 1
    assert transcription["span"] == [0, len(BODY)]
    assert metadata["original_sources"][0]["source_revision_id"] == imported.source_revision_id
    assert tool["content"].endswith(BODY)
    assert list(message_texts(service.requests[-1]))


@pytest.mark.asyncio
async def test_short_visual_observation_keeps_its_type_outside_original_quotations(
    kb_dir, tmp_path
):
    import pymupdf

    from ultrakb.application.recognition import retain_recognition
    from ultrakb.application.recompilation import recompile_document
    from ultrakb.config import LlmCredentialBundle
    from ultrakb.llm_execution import CompletionExecutor, ModelCallPolicy, RoleBindings
    from ultrakb.recognition import RecognitionSettings, prepare_pdf, project_result, read_result
    from ultrakb.recognition.store import RecognitionStore
    from ultrakb.recognition.vision import VisionDescriber
    from ultrakb.storage.catalog_store import CatalogStore

    diagram = make_pdf(tmp_path / "diagram.pdf", "diagram_raster")
    with pymupdf.open(diagram) as pdf:
        pixels = pdf[0].get_pixmap().tobytes("png")
    original = tmp_path / "native-pressure.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=595, height=842)
        page.insert_textbox(
            (42, 80, 552, 240),
            BODY
            + "\nRecord ID PT_104.\nKeep the isolation valve closed."
            + "\nFollow the maintenance safeguards.",
            fontsize=16,
        )
        page.insert_image((50, 260, 550, 720), stream=pixels)
        pdf.save(original)
    scope = published_scope(kb_dir)
    identity = scope.knowledge.identity
    revision = CatalogStore(kb_dir, identity).admit(original, source_key="pressure")
    observation = json.dumps(
        {
            "description": "The dial appears to indicate 99 kPa.",
            "objects": ["dial"],
            "relations": [],
            "contains_text": "no",
            "uncertainties": ["The digits are uncertain."],
        }
    )
    with StreamTransport([{"content": observation}]) as vision_service:
        describer = VisionDescriber(
            CompletionExecutor(
                RoleBindings(
                    None,
                    LlmCredentialBundle(),
                    vision_model="openai/gpt-4o-mini",
                    vision_bundle=LlmCredentialBundle(
                        api_key="offline-vision-fixture", base_url=vision_service.url
                    ),
                    vision_verified=True,
                ),
                ModelCallPolicy(max_calls=1, retries=0),
            )
        )
        with RecognitionStore(kb_dir, identity).scope("typed-visual") as owner:
            prepared = prepare_pdf(
                kb_dir,
                identity,
                revision.revision_id,
                operation_id="typed-visual",
                owner=owner,
                settings=RecognitionSettings(vision=True, max_vision_calls=1),
                vision=describer,
            )
            frozen = read_result(kb_dir, identity, prepared.request_id, owner=owner)
            retain_recognition(kb_dir, identity, prepared, owner=owner, doc_name="pressure")
    assert frozen.gate == "ready"
    assert {item.kind for item in frozen.evidence} == {"native_text", "visual_description"}
    save_config(
        kb_dir / ".ultrakb/config.yaml",
        {
            "model": "openai/gpt-4o-mini",
            "model_policy": {"max_calls": 6, "concurrency": 1, "retries": 0},
            "model_capacity": {"max_input_tokens": 65536, "tokenizer_model": "gpt-4o-mini"},
        },
    )
    target = CatalogStore(kb_dir, identity).unit_for_source(revision.source_id, key="body")
    responses = [
        {"content": json.dumps({"description": "Pressure notice", "content": "[[original:x1.1]]"})},
        {"content": json.dumps({"concepts": [], "entities": []})},
    ]
    with StreamTransport(responses) as main_service:
        (kb_dir / ".env").write_text(
            "LLM_API_KEY=offline-main-fixture\nOPENAI_API_BASE=" + main_service.url + "\n"
        )
        result = await recompile_document(
            kb_dir, revision.source_id, unit_id=target.unit_id, scope=published_scope(kb_dir)
        )
    assert result.status == "compiled", (result.message, result.quality)
    messages = list(message_texts(main_service.requests[0]))
    catalog = json.loads(
        next(t for t in messages if t.startswith("Original excerpt catalog:\n")).split("\n", 1)[1]
    )
    [source] = catalog["sources"]
    types = source.get("evidence_types", [])
    assert {item["kind"] for item in types} == {"native_text", "visual_description"}
    projection = project_result(frozen).text
    visual = next(item for item in types if item["kind"] == "visual_description")
    start, end = visual["span"]
    assert "99 kPa" in projection[start:end]
    assert visual["page"] == 1 and visual["uncertainty"]
    assert "99 kPa" not in json.dumps(catalog["blocks"])
    assert any("10 kPa" in json.dumps(block) for block in catalog["blocks"])
    from ultrakb.application.conversations import ask_question

    responses = [
        {
            "tool_calls": [
                {
                    "index": 0,
                    "id": "read-native-and-visual",
                    "type": "function",
                    "function": {
                        "name": "read_file",
                        "arguments": json.dumps({"path": f"sources/{target.doc_name}.md"}),
                    },
                }
            ]
        },
        {"content": "The source states 10 kPa; the image observation is uncertain."},
    ]
    with StreamTransport(responses) as question_service:
        (kb_dir / ".env").write_text(
            "LLM_API_KEY=offline-visual-question\nOPENAI_API_BASE=" + question_service.url + "\n"
        )
        answer = await ask_question(
            kb_dir, "Read the source and its visual caveat.", scope=published_scope(kb_dir)
        )
    assert answer.status == "completed"
    [tool] = [m for m in question_service.requests[-1]["messages"] if m["role"] == "tool"]
    metadata = json.loads(tool["content"].split("Reading metadata: ", 1)[1].split("\n", 1)[0])
    assert {item["kind"] for item in metadata["evidence_types"]} == {
        "native_text",
        "visual_description",
    }
    [observation] = [e for e in metadata["evidence_types"] if e["kind"] == "visual_description"]
    assert observation["uncertainty"] == ["The digits are uncertain."]
    assert observation["span"] == visual["span"]
    assert list(message_texts(question_service.requests[-1]))
