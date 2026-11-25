"""Tests for P1-2 (QA speed & Wiki recall) and P1-3 (chunking, compile profile, get_image)."""

from __future__ import annotations

import base64
import hashlib
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from agents import Agent, ToolOutputImage, ToolOutputText
from agents.model_settings import ModelSettings
from agents.tool_context import ToolContext
from reading_fixtures import publish_original
from test_answer_evidence_regression import selection
from test_llm_execution import executor_for
from verification_data import publish_pages

from ultrakb.agent.compile_plan import CompilePlan, PlanGroup
from ultrakb.agent.compiler import (
    _CONCEPTS_PLAN_USER,
    FAST_MAX_CONCEPTS_PER_DOC,
    FAST_MAX_ENTITIES_PER_DOC,
    _apply_fast_compile_profile,
    resolve_compile_profile,
)
from ultrakb.agent.query import build_query_agent
from ultrakb.agent.query_evidence import is_vision_capable_model, restrict_query_agent
from ultrakb.config import LlmCredentialBundle, resolve_model_settings, set_parallel_tool_calls
from ultrakb.converter import _materialize_parsed_document
from ultrakb.llm_runtime import default_parallel_tool_calls_for_model
from ultrakb.parsing.builtin_light import (
    LONG_MARKDOWN_CHUNK_THRESHOLD,
    BuiltinLightParser,
    chunk_long_markdown,
)
from ultrakb.parsing.contracts import LayoutMode, ParsedDocument, ParseOptions
from ultrakb.source_context import ANSWER_SOURCE_RULES

pytest_plugins = ("test_vendor_sdk",)

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAADUlEQVR4nGP4z8BAEmIY1TdqEQYAAABJRU5ErkJggg=="
)


async def _invoke_tool(agent: Agent, name: str, **arguments):
    tool = next(tool for tool in agent.tools if tool.name == name)
    payload = json.dumps(arguments, ensure_ascii=False)
    return await tool.on_invoke_tool(
        ToolContext(
            context=None, tool_name=name, tool_call_id="qa-speed-test", tool_arguments=payload
        ),
        payload,
    )


def _create_long_docx(path: Path, *, sections: int = 5, repeat_per_section: int = 18) -> Path:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    body_xml: list[str] = []
    for idx in range(1, sections + 1):
        body_xml.append(
            '<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr>'
            f"<w:r><w:t>Chapter {idx}: Architecture Specification</w:t></w:r></w:p>"
        )
        for para in range(repeat_per_section):
            text = (
                f"Section {idx} paragraph {para + 1}: Cluster node telemetry reports "
                "deterministic failover parameters, slot limits, and recovery checkpoints "
                "for reproducible operational verification."
            )
            body_xml.append(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>")
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body_xml)}</w:body>"
        "</w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document_xml)
    return path


# ---------------------------------------------------------------------------
# 1. Small KB zero-LLM local pre-filter + Wiki title recall + Large KB pruning
# ---------------------------------------------------------------------------


def test_small_kb_local_prefilter_zero_llm_calls_and_wiki_title_recall(kb_dir, model_service):
    from ultrakb.config_state import capture_config
    from ultrakb.context.knowledge import KnowledgeRetrieval
    from ultrakb.locks import atomic_write_text, kb_ingest_lock
    from ultrakb.model_tokenizer import question_measure

    atomic_write_text(
        kb_dir / "wiki/sources/alpha.md",
        "# Alpha Runtime\n\nAlpha schedules 12 worker slots under full load.",
    )
    atomic_write_text(
        kb_dir / "wiki/sources/beta.md",
        "# Beta Storage\n\nBeta uses write-ahead logging and 24 IO queues.",
    )
    publish_pages(
        kb_dir,
        {
            "summaries/alpha.md": (
                b"---\ntype: Summary\nfull_text: sources/alpha.md\n"
                b"description: Alpha scheduler overview\n---\n"
                b"# Alpha Summary\n\nAlpha scheduler controls worker slot capacity.\n"
            ),
            "concepts/slot-scheduling.md": (
                b"---\ntype: Concept\nsources: [summaries/alpha.md]\n"
                b"title: Slot Scheduling Policy\n"
                b"description: Bounded slot scheduling across Alpha workers\n---\n"
                b"# Slot Scheduling Policy\n\n"
                b"Explains how worker slots are allocated under full load.\n"
            ),
            "entities/alpha-engine.md": (
                b"---\ntype: Entity\nsources: [summaries/alpha.md]\n"
                b"title: Alpha Engine\n---\n"
                b"# Alpha Engine\n\nCore scheduler engine handling 12 worker slots.\n"
            ),
        },
    )
    captured = selection(kb_dir)
    executor = executor_for(model_service)
    with kb_ingest_lock(kb_dir / ".ultrakb"):
        executor.question_capacity = question_measure(capture_config(kb_dir))

    retrieval = KnowledgeRetrieval(captured, executor)
    result = retrieval.search("Slot Scheduling Policy worker slots")

    assert result["status"] == "completed", result
    assert result["retrieval_mode"] == "local_prefilter"
    assert model_service.requests == []
    assert executor.stage_calls.get("retrieval", 0) == 0
    assert any(hit["doc_name"] == "alpha" for hit in result["hits"])
    wiki_paths = {hit["path"] for hit in result["wiki_hits"]}
    assert "concepts/slot-scheduling.md" in wiki_paths
    assert any(p.startswith(("summaries/", "concepts/", "entities/")) for p in wiki_paths)
    # Static boilerplate interpretation should no longer bloat ordinary hits.
    assert all("interpretation" not in hit for hit in result["hits"])


def test_large_kb_low_confidence_prunes_tree_and_uses_max_turns_3(
    kb_dir, model_service, monkeypatch
):
    from ultrakb.config_state import capture_config
    from ultrakb.context.knowledge import (
        CONDB_LARGE_KB_MAX_TURNS,
        CONDB_PRUNE_TOP_DOCS,
        KnowledgeRetrieval,
    )
    from ultrakb.locks import atomic_write_text, kb_ingest_lock
    from ultrakb.model_tokenizer import question_measure

    # Create 18 documents (> 15 threshold) in English.
    for idx in range(1, 19):
        atomic_write_text(
            kb_dir / f"wiki/sources/doc-{idx:02d}.md",
            f"# Document {idx:02d}\n\nSubsystem {idx:02d} manages queue {idx * 10}.",
        )
    captured = selection(kb_dir)
    executor = executor_for(model_service)
    with kb_ingest_lock(kb_dir / ".ultrakb"):
        executor.question_capacity = question_measure(capture_config(kb_dir))

    observed: dict[str, object] = {}

    import contextdb

    def fake_query(self, tree_id, question, **options):
        root_id = self.storage.get_root_id(tree_id)
        pruned_children = self.storage.get_children(tree_id, root_id)
        observed["max_turns"] = options.get("max_turns")
        observed["pruned_root_count"] = len(pruned_children)
        return SimpleNamespace(node_ids=[pruned_children[0].node_id])

    monkeypatch.setattr(contextdb.ConDB, "query", fake_query)

    retrieval = KnowledgeRetrieval(captured, executor)
    # Cross-lingual query yields zero lexical overlap -> low confidence -> pruned ConDB beam search.
    result = retrieval.search("完全不匹配的跨语言概念查询")

    assert result["status"] == "completed", result
    assert result["retrieval_mode"] == "condb_beam"
    assert observed["max_turns"] == CONDB_LARGE_KB_MAX_TURNS == 3
    assert observed["pruned_root_count"] == CONDB_PRUNE_TOP_DOCS == 15


# ---------------------------------------------------------------------------
# 2. parallel_tool_calls defaults + Bedrock/Converse fallback + prompt cleanup
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model,expected",
    [
        ("gpt-4o", True),
        ("gpt-4o-mini", True),
        ("openai/gpt-4.1", True),
        ("deepseek/deepseek-chat", True),
        ("anthropic/claude-sonnet-4-5", True),
        ("openai/custom-gateway-model", True),
        ("bedrock/anthropic.claude-3-5-sonnet-20241022-v2:0", False),
        ("bedrock/eu.anthropic.claude-sonnet-4-6", False),
        ("bedrock_converse/anthropic.claude-3-5-sonnet", False),
        ("converse/claude-3-7-sonnet", False),
    ],
)
def test_parallel_tool_calls_defaults_and_bedrock_fallback(tmp_path, model, expected):
    set_parallel_tool_calls(None, False)
    assert default_parallel_tool_calls_for_model(model) is expected
    assert resolve_model_settings(model=model)["parallel_tool_calls"] is expected

    agent = build_query_agent(str(tmp_path), model)
    assert agent.model_settings.parallel_tool_calls is expected
    assert "Before each tool call" not in (agent.instructions or "")

    # Bundle without explicit parallel_tool_calls follows the same model-aware default.
    bundle = LlmCredentialBundle(api_key="test-key", base_url="https://api.example.com/v1")
    bundled_agent = build_query_agent(str(tmp_path), model, bundle=bundle)
    assert bundled_agent.model_settings.parallel_tool_calls is expected


def test_parallel_tool_calls_explicit_config_still_overrides(tmp_path):
    set_parallel_tool_calls(False, True)
    assert build_query_agent(str(tmp_path), "gpt-4o").model_settings.parallel_tool_calls is False

    set_parallel_tool_calls(True, True)
    assert (
        build_query_agent(
            str(tmp_path), "bedrock/anthropic.claude-3-5-sonnet"
        ).model_settings.parallel_tool_calls
        is True
    )


# ---------------------------------------------------------------------------
# 3. ANSWER_SOURCE_RULES <= 1,500 chars & lean tool envelopes
# ---------------------------------------------------------------------------


def test_answer_source_rules_compressed_under_1500_chars():
    assert len(ANSWER_SOURCE_RULES) <= 1500
    lowered = ANSWER_SOURCE_RULES.lower()
    # Core invariants preserved:
    assert "original sources" in lowered
    assert "core conclusion" in lowered
    assert "never fabricate" in lowered
    assert "continuation_action" in lowered
    assert "get_image" in lowered


# ---------------------------------------------------------------------------
# 4. Long Office (.docx) & Markdown auto-chunking with unit_kind="page"
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_long_docx_fallback_auto_chunks_into_multiple_pages_with_unit_kind_page(tmp_path: Path):
    docx_path = _create_long_docx(tmp_path / "long_spec.docx", sections=6, repeat_per_section=16)
    parser = BuiltinLightParser()
    parsed = parser.parse(docx_path, options=ParseOptions())

    assert parsed.provider_id == "builtin_light"
    assert len(parsed.markdown) > LONG_MARKDOWN_CHUNK_THRESHOLD
    assert len(parsed.pages) >= 2
    assert [page.page_number for page in parsed.pages] == list(range(1, len(parsed.pages) + 1))

    sources_dir = tmp_path / "wiki/sources"
    images_dir = sources_dir / "images/long_spec"
    sources_dir.mkdir(parents=True)
    images_dir.mkdir(parents=True)
    _materialize_parsed_document(
        parsed,
        doc_name="long_spec",
        sources_dir=sources_dir,
        images_dir=images_dir,
        config={},
        source_ext=".docx",
    )
    records = json.loads((sources_dir / "long_spec.json").read_text(encoding="utf-8"))
    assert len(records) >= 2
    assert [r["page"] for r in records] == list(range(1, len(records) + 1))
    assert all(r["unit_kind"] == "page" for r in records)
    assert all(isinstance(r.get("title"), str) and r["title"] for r in records)
    assert all(r["content"].strip() for r in records)


@pytest.mark.unit
def test_materialize_auto_chunks_external_parser_empty_pages_docx(tmp_path: Path):
    """When a parser returns pages=() for a >4000-char Office doc, materialization chunks it."""
    sections = "\n\n".join(
        f"## Section {i}\n\n" + ("Detailed specification paragraph with exact values. " * 30)
        for i in range(1, 6)
    )
    assert len(sections) > LONG_MARKDOWN_CHUNK_THRESHOLD
    assert len(chunk_long_markdown(sections)) >= 2

    parsed = ParsedDocument(
        markdown=sections,
        pages=(),
        assets=(),
        layout_mode=LayoutMode.STRUCTURED_MARKDOWN,
        provider_id="docling_serve",
    )
    sources_dir = tmp_path / "wiki/sources"
    images_dir = sources_dir / "images/ext_doc"
    sources_dir.mkdir(parents=True)
    images_dir.mkdir(parents=True)
    _materialize_parsed_document(
        parsed,
        doc_name="ext_doc",
        sources_dir=sources_dir,
        images_dir=images_dir,
        config={},
        source_ext=".docx",
    )
    records = json.loads((sources_dir / "ext_doc.json").read_text(encoding="utf-8"))
    assert len(records) >= 2
    assert [r["page"] for r in records] == list(range(1, len(records) + 1))
    assert all(r["unit_kind"] == "page" for r in records)
    assert all(r.get("title", "").startswith("Section ") for r in records)


# ---------------------------------------------------------------------------
# 5. Conditional SHA-256-pinned get_image registration for vision models
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model,expected",
    [
        ("gpt-4o", True),
        ("litellm/openai/gpt-4.1-mini", True),
        ("anthropic/claude-3-7-sonnet", True),
        ("claude-sonnet-4-5", True),
        ("gemini/gemini-2.5-pro", True),
        ("qwen-vl-max", True),
        ("qwen2.5-vl-72b", True),
        ("glm-4v-plus", True),
        ("deepseek/deepseek-chat", False),
        ("deepseek/deepseek-flash", False),
        ("deepseek/deepseek-reasoner", False),
        ("qwen-max", False),
        (None, False),
    ],
)
def test_vision_model_detection(model, expected):
    assert is_vision_capable_model(model) is expected


@pytest.mark.asyncio
async def test_get_image_registered_only_for_vision_models_and_sha256_pinned(kb_dir):
    img_rel = "sources/images/manual/fig1.png"
    img_path = kb_dir / "wiki" / img_rel
    img_path.parent.mkdir(parents=True, exist_ok=True)
    img_path.write_bytes(_TINY_PNG)
    publish_original(
        kb_dir,
        [
            {
                "page": 1,
                "unit_kind": "page",
                "content": "See diagram ![fig](images/manual/fig1.png).",
                "images": [{"path": img_rel}],
            }
        ],
    )
    captured = selection(kb_dir)

    # Non-vision model: get_image MUST NOT be registered.
    text_agent = restrict_query_agent(
        Agent(name="text-only", instructions="", model="litellm/deepseek/deepseek-chat"),
        captured,
    )
    assert "get_image" not in {t.name for t in text_agent.tools}

    # Vision model: get_image IS registered and returns SHA-256 pinned image payload.
    vision_agent = restrict_query_agent(
        Agent(name="vision", instructions="", model="litellm/openai/gpt-4o"),
        captured,
    )
    assert "get_image" in {t.name for t in vision_agent.tools}
    assert "get_image" in (vision_agent.instructions or "")

    # Mutate working copy on disk after snapshot pinning: get_image MUST still serve exact
    # pinned snapshot bytes (matching expected SHA-256 digest), never cross-version pixels.
    img_path.write_bytes(b"corrupted-newer-version")
    output = await _invoke_tool(vision_agent, "get_image", image_path=img_rel)
    assert isinstance(output, list)
    image_part = next(item for item in output if isinstance(item, ToolOutputImage))
    text_part = next(item for item in output if isinstance(item, ToolOutputText))
    assert image_part.image_url is not None
    assert image_part.image_url.startswith("data:image/png;base64,")
    decoded = base64.b64decode(image_part.image_url.split(",", 1)[1])
    assert decoded == _TINY_PNG
    meta = json.loads(text_part.text)
    assert meta["path"] == img_rel
    assert meta["content_digest"] == hashlib.sha256(_TINY_PNG).hexdigest()

    # Explicit multimodal flag on an otherwise unrecognized custom model also enables get_image.
    custom_mm = restrict_query_agent(
        Agent(
            name="custom-mm",
            instructions="",
            model="litellm/openai/my-internal-model",
            model_settings=ModelSettings(extra_args={"multimodal": True}),
        ),
        captured,
    )
    assert "get_image" in {t.name for t in custom_mm.tools}


# ---------------------------------------------------------------------------
# 6. Entity bloat suppression & compile_profile ("standard" / "fast")
# ---------------------------------------------------------------------------


def test_entity_prompt_capped_to_3_6_and_compile_profile_controls(monkeypatch):
    assert "3-6" in _CONCEPTS_PLAN_USER
    assert "5-15" not in _CONCEPTS_PLAN_USER

    monkeypatch.delenv("ULTRAKB_COMPILE_PROFILE", raising=False)
    assert resolve_compile_profile({}) == "standard"
    assert resolve_compile_profile({"compile_profile": "fast"}) == "fast"
    monkeypatch.setenv("ULTRAKB_COMPILE_PROFILE", "fast")
    assert resolve_compile_profile({"compile_profile": "standard"}) == "fast"
    assert resolve_compile_profile({"compile_profile": "fast"}, explicit="standard") == "standard"

    plan = CompilePlan(
        concepts=PlanGroup(
            create=[{"name": f"c{i}", "title": f"C{i}"} for i in range(6)],
            update=[{"name": "existing-c", "title": "Existing C", "brief": "add note"}],
            related=[],
        ),
        entities=PlanGroup(
            create=[{"name": f"e{i}", "title": f"E{i}", "type": "product"} for i in range(7)],
            update=[{"name": "existing-e", "title": "Existing E", "type": "organization"}],
            related=[],
        ),
    )
    _apply_fast_compile_profile(plan)
    assert len(plan.concepts.create) == FAST_MAX_CONCEPTS_PER_DOC == 3
    assert len(plan.entities.create) == FAST_MAX_ENTITIES_PER_DOC == 3
    assert plan.concepts.update == []
    assert plan.entities.update == []
    assert "existing-c" in plan.concepts.related
    assert "existing-e" in plan.entities.related
