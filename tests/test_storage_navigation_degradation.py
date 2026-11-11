"""A coarse physical index remains publishable, retained, and explicitly reported."""

import json

import pytest
from stream_transport import StreamTransport
from test_storage_indexing import indexing_response
from test_storage_questions import question_knowledge

from tests.physical_navigation_fixtures import PhysicalNavigationLLM
from ultrakb.application.recompilation import recompile_document
from ultrakb.application.views import storage_scope
from ultrakb.config import load_config, save_config
from ultrakb.locks import atomic_write_json
from ultrakb.processing_policy import classify_markdown_tokens
from ultrakb.source_contract import NATIVE_PAGE_POLICY
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.index_store import IndexStore
from ultrakb.storage.knowledge_store import KnowledgeStore

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
@pytest.mark.parametrize("root_failure", [False, True], ids=["parent", "document-range"])
async def test_coarse_index_publishes_full_pages_and_retains_its_quality_on_recompile(
    tmp_path, root_failure
):
    root, identity, _ = question_knowledge(tmp_path)
    text = ["3.2.4 虚拟机管理\nThe value is 17.\n", "Middle original.\n", "Final original.\n"]
    if not root_failure:
        text[1:2] = ["Middle original 17. " * 800 + "\n" for _ in range(10)]
        text.insert(0, "3.2.3 Storage\nPrevious original.\n")
    pages = [
        {
            "page": number,
            "unit_kind": "page",
            "content": content,
            "source_structure_policy": NATIVE_PAGE_POLICY,
            "content_spans": [],
            "images": [],
            "image_reference_spans": [],
        }
        for number, content in enumerate(text, 1)
    ]
    body, native = tmp_path / "fixture.md", tmp_path / "fixture.json"
    body.write_text("".join(text))
    atomic_write_json(native, pages)
    catalog = CatalogStore(root, identity)
    source = catalog.admit(body, source_key="fixture")
    processing = catalog.retain_processing(
        source.revision_id,
        {"fixture.md": body, "fixture.json": native},
        body_path="fixture.md",
        source_path="fixture.json",
        source_kind="pages",
        fingerprint="native-pages-v1",
        operation_id="native-pages",
        decision=classify_markdown_tokens(5001),
    )
    unit = catalog.plan_unit(processing.processing_id, key="body", doc_name="fixture")
    body.unlink()
    native.unlink()
    save_config(
        root / ".ultrakb/config.yaml",
        {
            **load_config(root / ".ultrakb/config.yaml"),
            "model_policy": {"max_calls": 40, "retries": 0},
        },
    )
    roots = [{"title": 123, "structure": "3.2.4", "physical_index": 1}]
    if not root_failure:
        roots = [
            {"title": "Storage", "structure": "3.2.3", "physical_index": 1},
            {"title": "虚拟机管理", "structure": "3.2.4", "physical_index": 2},
        ]
    runtime = PhysicalNavigationLLM(roots, [])

    def response(request, number):
        prompt = "\n".join(str(message.get("content", "")) for message in request["messages"])
        if "your task is to generate the tree structure of the document" in prompt:
            return {"content": runtime.complete(request["messages"], stage="structure").text}
        if "Previous tree structure" in prompt:
            return {"content": "[]"}
        if "\nNode work:\n" in prompt:
            payload = json.loads(prompt.split("\nNode work:\n", 1)[1])
            if payload["operation"] in {"heading", "start"}:
                return {"content": runtime.complete(request["messages"], stage="verification").text}
        if (
            "toc_detected" in prompt
            or "start_begin" in prompt
            or "The given section title is" in prompt
        ):
            return {"content": runtime.complete(request["messages"], stage="verification").text}
        return indexing_response(request, number)

    with StreamTransport(response) as service:
        (root / ".env").write_text(f"LLM_API_KEY=offline-test-key\nOPENAI_API_BASE={service.url}\n")
        for attempt in range(2):
            result = await recompile_document(
                root, unit.source_id, unit_id=unit.unit_id, scope=storage_scope(root, identity)
            )
            assert result.status == "compiled", result.message
            assert not result.unfinished
            assert "navigation_coarse" in result.quality
            bound = KnowledgeStore(root, identity).bind()
            [index] = bound.index_revisions()
            document = IndexStore(root, identity).document(index)
            assert document["pages"] == pages
            assert document["navigation_status"] == "coarse"
            coarse = [node for node in document["structure"] if node.get("navigation_status")]
            assert len(coarse) == 1
            if not root_failure:
                assert coarse[0]["title"] == "虚拟机管理"
                assert coarse[0]["navigation_diagnostic"] == "SubtreeQualityError"
            assert (
                "navigation_coarse"
                in KnowledgeStore(root, identity)
                .compilation_outcome(bound.publication.revision_id)
                .quality
            )
            if attempt == 0:
                index_generation_calls = runtime.generations
            else:
                assert runtime.generations == index_generation_calls
