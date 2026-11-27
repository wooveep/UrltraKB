"""OCR/vision switches feed the real import, publication, Reader and question chain.

Only the provider boundary is scripted; these are integration checks, not an OCR
accuracy benchmark or proof of any remote deployment's capabilities.
"""

import asyncio
import json
import os
from pathlib import Path

import pymupdf
import pytest
from recognition_business_fixtures import indexed_provider, read_tool
from recognition_cloud_fixtures import PaddleJobs
from recognition_fixtures import make_pdf
from stream_transport import StreamTransport

from ultrakb.application.conversations import ask_question
from ultrakb.application.documents import import_document
from ultrakb.application.execution import ExecutionContext
from ultrakb.application.recognition_actions import continue_recognition, preview_recognition
from ultrakb.application.recompilation import recompile_document
from ultrakb.application.views import published_scope
from ultrakb.config import save_config
from ultrakb.documents import read_document_source
from ultrakb.recognition.ocr import GenerationProfile, OcrOutput
from ultrakb.recognition_config import vision_connection_identity

pytestmark = pytest.mark.integration

BODY = "The pressure is 10 kPa. Do not exceed 25 C."
OBSERVATION = "A blue square connects to a red circle."


def source_pdf(tmp_path, *, scanned):
    source = make_pdf(tmp_path / "manual.pdf", "scan" if scanned else "native", pages=[BODY])
    if not scanned:
        diagram = make_pdf(tmp_path / "diagram.pdf", "diagram_raster")
        with pymupdf.open(diagram) as pdf:
            pixels = pdf[0].get_pixmap().tobytes("png")
        with pymupdf.open(source) as pdf:
            pdf[0].insert_image((50, 300, 550, 750), stream=pixels)
            data = pdf.tobytes()
        source.write_bytes(data)
    return source


def configure(
    kb_dir, main, vision, jobs, *, route, visual, main_enabled=True, validation_mode=None
):
    model = "openai/gpt-4o-mini"
    cfg = {
        "model": model,
        "model_policy": {"max_calls": 32, "concurrency": 1, "retries": 0},
        "model_capacity": {"max_input_tokens": 65536, "tokenizer_model": "gpt-4o-mini"},
        "ocr": {
            "mode": "off" if route == "off" else "auto",
            "backend": "cloud_full" if route == "cloud" else "local_light",
            "endpoint": jobs.url + "/jobs",
        },
        "vision": {
            "enabled": visual,
            "model": model,
            "endpoint": vision.url,
            "verified_connection": vision_connection_identity(model, vision.url),
        },
    }
    if validation_mode is not None:
        cfg["validation_mode"] = validation_mode
    save_config(kb_dir / ".ultrakb/config.yaml", cfg)
    (kb_dir / ".env").write_text(
        "LLM_API_KEY=" + ("offline-business-main" if main_enabled else "") + "\n"
        "OPENAI_API_BASE=" + main.url + "\n"
        "ULTRAKB_OCR_API_KEY=offline-business-ocr\n"
        "ULTRAKB_OCR_CREDENTIAL_ENDPOINT=" + jobs.url + "/jobs\n"
        "ULTRAKB_VISION_API_KEY=offline-business-vision\n"
        "ULTRAKB_VISION_CREDENTIAL_ENDPOINT=" + vision.url + "\n"
    )


def visual_response(*, contains_text="no"):
    return {
        "content": json.dumps(
            {
                "description": OBSERVATION,
                "objects": ["blue square", "red circle"],
                "relations": ["connected"],
                "contains_text": contains_text,
                "uncertainties": [],
            }
        )
    }


def compilation_responses():
    return [
        {"content": json.dumps({"description": "Pressure notice", "content": BODY})},
        {"content": json.dumps({"concepts": [], "entities": []})},
    ]


def ocr_provider(calls):
    def recognize(image, attempt):
        calls.append(attempt.page)
        return OcrOutput(
            text=BODY,
            raw=b'{"fixture":"external OCR provider"}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"model": "a" * 64}
            ),
        )

    return recognize


def text_only(requests):
    for request in requests:
        for message in request["messages"]:
            content = message.get("content")
            if isinstance(content, list):
                assert all(part["type"] == "text" for part in content)


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["off", "local", "cloud"])
@pytest.mark.parametrize("visual", [False, True], ids=["vision-off", "vision-on"])
async def test_optional_recognition_reaches_published_knowledge_reader_and_questions(
    kb_dir, tmp_path, route, visual
):
    calls = []
    ocr = ocr_provider(calls)
    original = source_pdf(tmp_path, scanned=route != "off")
    original_bytes = original.read_bytes()
    with (
        PaddleJobs(markdown_text=BODY) as jobs,
        StreamTransport([visual_response()]) as vision,
        StreamTransport(compilation_responses()) as main,
    ):
        configure(kb_dir, main, vision, jobs, route=route, visual=visual)
        result = await asyncio.to_thread(
            import_document,
            kb_dir,
            original,
            context=ExecutionContext(recognition_ocr=ocr if route == "local" else None),
            scope=published_scope(kb_dir),
        )
        assert result.status == "added", (result.message, result.units)
        [unit] = result.units
        assert unit.knowledge_revision_id
        source = read_document_source(
            kb_dir, result.source_id, unit_revision_id=unit.target_revision_id
        )
        assert BODY in source["content"]
        assert (OBSERVATION in source["content"]) == visual
        assert original.read_bytes() == original_bytes
        assert BODY in (kb_dir / "wiki/summaries" / (unit.doc_name + ".md")).read_text()
        assert calls == ([1] if route == "local" else [])
        assert sum(method == "POST" for method, *_ in jobs.requests) == (route == "cloud")
        assert len(vision.requests) == int(visual)
        if visual:
            assert any(
                part["type"] == "image_url"
                for message in vision.requests[0]["messages"]
                if isinstance(message.get("content"), list)
                for part in message["content"]
            )
        main.responses.extend(
            [
                read_tool("get_page_content", {"doc_name": unit.doc_name, "pages": "1"}),
                {"content": BODY + " See page 1. It does not contain any material from page 3."},
            ]
        )
        answer = await ask_question(kb_dir, "Read the retained pressure notice.")
        assert answer.status == "completed"
        [reference] = answer.citations["references"]
        assert reference["source_revision_id"] == result.source_revision_id
        assert reference["locations"] == [{"pages": [1]}]
        from ultrakb.application.answer_citations import read_answer_reference_page

        retained = read_answer_reference_page(kb_dir, reference, 1)
        assert BODY in retained["content"]
        [tool] = [message for message in main.requests[-1]["messages"] if message["role"] == "tool"]
        assert BODY in tool["content"]
        assert (OBSERVATION in tool["content"]) == visual
        main.responses.extend(compilation_responses())
        recompiled = await recompile_document(
            kb_dir, result.source_id, unit_id=unit.unit_id, scope=published_scope(kb_dir)
        )
        assert recompiled.status == "compiled", recompiled.message
        retained_source = read_document_source(
            kb_dir, result.source_id, unit_revision_id=unit.target_revision_id
        )
        assert retained_source["content"] == source["content"]
        assert retained_source["recognition"] == source["recognition"]
        assert calls == ([1] if route == "local" else [])
        assert sum(method == "POST" for method, *_ in jobs.requests) == (route == "cloud")
        assert len(vision.requests) == int(visual)
        text_only(main.requests)


@pytest.mark.parametrize("visual", [False, True], ids=["vision-off", "vision-on"])
def test_enabling_ocr_continues_a_retained_scan_and_keeps_the_old_reader(kb_dir, tmp_path, visual):
    calls = []
    with (
        PaddleJobs() as jobs,
        StreamTransport(
            [visual_response(contains_text="yes"), visual_response(contains_text="yes")]
        ) as vision,
        StreamTransport(compilation_responses()) as main,
    ):
        configure(kb_dir, main, vision, jobs, route="off", visual=visual, validation_mode="strict")
        original = source_pdf(tmp_path, scanned=True)
        paused = import_document(kb_dir, original)
        [old_unit] = paused.units
        assert old_unit.status == "paused_required_body_gap"
        old_source = read_document_source(
            kb_dir, paused.source_id, unit_revision_id=old_unit.target_revision_id
        )
        assert main.requests == []
        assert jobs.requests == []
        assert len(vision.requests) == int(visual)
        original.unlink()

        configure(kb_dir, main, vision, jobs, route="local", visual=visual)
        preview = preview_recognition(kb_dir, paused.source_id)
        context = ExecutionContext(recognition_ocr=ocr_provider(calls))
        completed = continue_recognition(kb_dir, preview, context=context)
        assert completed.status == "added", (completed.message, completed.units)
        [new_unit] = completed.units
        assert new_unit.knowledge_revision_id
        assert new_unit.target_revision_id != old_unit.target_revision_id
        assert BODY in read_document_source(kb_dir, paused.source_id)["content"]
        retained_source = read_document_source(
            kb_dir, paused.source_id, unit_revision_id=old_unit.target_revision_id
        )
        assert retained_source["content"] == old_source["content"]
        assert retained_source["recognition"] == old_source["recognition"]
        assert continue_recognition(kb_dir, preview) == completed
        assert calls == [1]
        assert jobs.requests == []
        text_only(main.requests)


@pytest.mark.asyncio
async def test_scanned_long_document_reaches_index_summary_reader_and_question(kb_dir, tmp_path):
    """Eleven distinct pages select the default long path, without seeding an index."""
    from ultrakb.storage.index_store import IndexStore

    headings = {1: "Intake circuit", 5: "Discharge circuit", 9: "Interlock circuit"}
    pages = [f"{headings.get(i, 'Inspection')}\nRecord PX{100 + i}.\n{BODY}" for i in range(1, 12)]
    original = make_pdf(tmp_path / "long-scan.pdf", pages=pages)
    calls = []

    def ocr(image, attempt):
        calls.append(attempt.page)
        return OcrOutput(
            text=pages[attempt.page - 1],
            raw=json.dumps({"page": attempt.page}).encode(),
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"model": "a" * 64}
            ),
        )

    with (
        PaddleJobs() as jobs,
        StreamTransport([]) as vision,
        StreamTransport(indexed_provider(headings, BODY)) as main,
    ):
        configure(kb_dir, main, vision, jobs, route="local", visual=False)
        imported = await asyncio.to_thread(
            import_document, kb_dir, original, context=ExecutionContext(recognition_ocr=ocr)
        )
        assert imported.status == "added", (imported.message, imported.units)
        [unit] = imported.units
        assert unit.execution_mode == "segmented"
        scope = published_scope(kb_dir)
        [index_id] = scope.knowledge.index_revisions()
        indexes = IndexStore(kb_dir, scope.knowledge.identity)
        assert indexes.revision(index_id).unit_revision_id == unit.target_revision_id
        document = indexes.document(index_id)
        assert [page["page"] for page in document["pages"]] == list(range(1, 12))
        assert [node["start_index"] for node in document["structure"]] == [1, 5, 9]
        assert calls == list(range(1, 12))
        original.unlink()
        selected = read_document_source(kb_dir, imported.source_id, pages="5")
        assert "PX105" in selected["content"]
        assert "PX101" not in selected["content"] and "PX111" not in selected["content"]
        assert BODY in (kb_dir / "wiki/summaries" / (unit.doc_name + ".md")).read_text()

        main.responses = [
            read_tool("get_page_content", {"doc_name": unit.doc_name, "pages": "5"}),
            {"content": "Record PX105. " + BODY},
        ]
        main.responses = [{}] * len(main.requests) + main.responses
        answer = await ask_question(kb_dir, "Read physical page 5 and report its record ID.")
        assert answer.status == "completed"
        tools = [m for m in main.requests[-1]["messages"] if m["role"] == "tool"]
        assert any("PX105" in message["content"] for message in tools)
        assert calls == list(range(1, 12))
        assert jobs.requests == vision.requests == []
        text_only(main.requests)


def test_main_configuration_continues_fixed_ocr_and_vision_after_switching_both_off(
    kb_dir, tmp_path
):
    calls = []
    with (
        PaddleJobs() as jobs,
        StreamTransport([visual_response()]) as vision,
        StreamTransport(compilation_responses()) as main,
    ):
        configure(kb_dir, main, vision, jobs, route="local", visual=True, main_enabled=False)
        original = source_pdf(tmp_path, scanned=True)
        retained = import_document(
            kb_dir, original, context=ExecutionContext(recognition_ocr=ocr_provider(calls))
        )
        [fixed] = retained.units
        assert fixed.status == "awaiting_model_configuration"
        assert (
            BODY
            in read_document_source(
                kb_dir, retained.source_id, unit_revision_id=fixed.target_revision_id
            )["content"]
        )
        assert main.requests == []
        assert calls == [1]
        assert len(vision.requests) == 1
        original.unlink()

        configure(kb_dir, main, vision, jobs, route="off", visual=False)
        preview = preview_recognition(kb_dir, retained.source_id, action="downstream_only")
        completed = continue_recognition(kb_dir, preview)
        assert completed.status == "added", (completed.message, completed.units)
        [unit] = completed.units
        assert unit.target_revision_id == fixed.target_revision_id
        assert unit.knowledge_revision_id
        source = read_document_source(kb_dir, retained.source_id)
        assert BODY in source["content"] and OBSERVATION in source["content"]
        assert continue_recognition(kb_dir, preview) == completed
        assert calls == [1]
        assert len(vision.requests) == 1
        assert jobs.requests == []
        text_only(main.requests)


@pytest.mark.native
@pytest.mark.asyncio
async def test_installed_cpu_finishes_business_chain_without_accuracy_thresholds(kb_dir, tmp_path):
    from ultrakb.recognition.local import LocalOCR

    supplied = os.environ.get("ULTRAKB_TEST_CPU_PROFILE")
    if not supplied:
        pytest.skip(
            "Explicit installed CPU profile required; this test never installs or downloads"
        )
    adapter = LocalOCR(Path(supplied))
    original = source_pdf(tmp_path, scanned=True)
    with (
        PaddleJobs() as jobs,
        StreamTransport([visual_response(contains_text="yes")]) as vision,
        StreamTransport(
            [
                {
                    "content": json.dumps(
                        {"description": "Recognized notice", "content": "[[original:x1.1]]"}
                    )
                },
                {"content": json.dumps({"concepts": [], "entities": []})},
            ]
        ) as main,
    ):
        configure(kb_dir, main, vision, jobs, route="local", visual=True)
        imported = await asyncio.to_thread(
            import_document, kb_dir, original, context=ExecutionContext(recognition_ocr=adapter)
        )
        assert imported.status == "added", (imported.message, imported.units)
        [unit] = imported.units
        assert unit.knowledge_revision_id
        source = read_document_source(kb_dir, imported.source_id)
        kinds = {item["kind"] for item in source["_evidence_types"]}
        assert kinds == {"ocr_transcription", "visual_description"}
        assert source["content"].strip()
        assert (kb_dir / "wiki/summaries" / (unit.doc_name + ".md")).read_text().strip()
        main.responses.extend(
            [
                read_tool("read_file", {"path": f"sources/{unit.doc_name}.md"}),
                {"content": "The recognized notice is available from the retained source."},
            ]
        )
        answer = await ask_question(kb_dir, "Read the recognized notice and its image description.")
        assert answer.status == "completed"
        tools = [m for m in main.requests[-1]["messages"] if m["role"] == "tool"]
        [tool] = tools
        metadata = json.loads(tool["content"].split("Reading metadata: ", 1)[1].split("\n", 1)[0])
        assert {item["kind"] for item in metadata["evidence_types"]} == kinds
        assert metadata["original_sources"][0]["source_revision_id"] == imported.source_revision_id
        transcription = next(
            item for item in source["_evidence_types"] if item["kind"] == "ocr_transcription"
        )
        start, end = transcription["span"]
        assert source["content"][start:end].strip() in tool["content"], (source, tool)
        assert len(vision.requests) == 1 and jobs.requests == []
        text_only(main.requests)
