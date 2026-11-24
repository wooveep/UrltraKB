"""Offline unit tests for custom OpenAI-compatible gateway & lenient capacity fallback."""

from __future__ import annotations

import pytest

from ultrakb.agent.document_summary import summary_capacity
from ultrakb.agent.managed_model import ManagedAgentModel, _ReceiptModel
from ultrakb.config import LlmCredentialBundle
from ultrakb.llm_bindings import RoleBindings
from ultrakb.llm_execution import CompletionExecutor, ModelCallPolicy, ModelRequest
from ultrakb.llm_request_options import prepare_request, resolve_litellm_model
from ultrakb.model_tokenizer import ContextCapacityError, question_measure


class _FakeSnapshot:
    def __init__(self, effective: dict, base_url: str | None = "https://gateway.example.com/v1"):
        self._values = {
            "effective": effective,
            "credentials": {
                "api_key": "test-key",
                "base_url": base_url,
                "timeout": 30.0,
                "extra_headers": {},
            },
            "tokenizer_asset": None,
        }

    def values(self) -> dict:
        return self._values


class TestResolveLitellmModel:
    def test_bare_custom_model_with_base_url_gets_openai_prefix(self):
        assert (
            resolve_litellm_model("deepseek-v4.1-flash-1017", "https://gateway.example.com/v1")
            == "openai/deepseek-v4.1-flash-1017"
        )
        assert (
            resolve_litellm_model("qwen3-max", "https://dashscope.example.com/compatible-mode/v1")
            == "openai/qwen3-max"
        )

    def test_prefixed_model_is_unchanged(self):
        assert (
            resolve_litellm_model(
                "openai/deepseek-v4.1-flash-1017", "https://gateway.example.com/v1"
            )
            == "openai/deepseek-v4.1-flash-1017"
        )
        assert (
            resolve_litellm_model("deepseek/deepseek-flash", "https://api.deepseek.com")
            == "deepseek/deepseek-flash"
        )
        assert (
            resolve_litellm_model("ollama_chat/qwen3", "http://localhost:11434")
            == "ollama_chat/qwen3"
        )

    def test_known_openai_model_is_unchanged(self):
        assert resolve_litellm_model("gpt-4o", "https://gateway.example.com/v1") == "gpt-4o"
        assert resolve_litellm_model("gpt-5.4", "https://api.openai.com/v1") == "gpt-5.4"

    def test_no_base_url_is_unchanged(self):
        assert resolve_litellm_model("deepseek-v4.1-flash-1017", None) == "deepseek-v4.1-flash-1017"

    def test_prepare_request_and_managed_agent_model_resolve_bare_custom_model(self):
        bundle = LlmCredentialBundle(
            api_key="test-key", base_url="https://gateway.example.com/v1", timeout=30.0
        )
        bindings = RoleBindings("deepseek-v4.1-flash-1017", bundle, model_table={})
        policy = ModelCallPolicy()
        request = ModelRequest(
            [{"role": "user", "content": "ping"}],
            operation="compile",
            stage="test",
        )
        kwargs = prepare_request(bindings, policy, "compile", request)
        assert kwargs["model"] == "openai/deepseek-v4.1-flash-1017"
        assert kwargs["base_url"] == "https://gateway.example.com/v1"
        # Public role binding keeps the configured model string intact.
        assert bindings.model("compile") == "deepseek-v4.1-flash-1017"

        executor = CompletionExecutor(bindings, policy)
        managed = ManagedAgentModel(executor)
        assert managed.model == "deepseek-v4.1-flash-1017"
        assert managed._adviser.model == "openai/deepseek-v4.1-flash-1017"
        receipt = _ReceiptModel(executor, observed=None)
        assert receipt.model == "openai/deepseek-v4.1-flash-1017"


class TestLenientCapacityFallback:
    def test_question_measure_falls_back_in_lenient_mode(self):
        snapshot = _FakeSnapshot(
            {
                "model": "openai/deepseek-v4.1-flash-1017",
                "validation_mode": "lenient",
            }
        )
        measure = question_measure(snapshot)
        assert measure.policy["source"] == "conservative_default"
        assert measure.policy["context_window_tokens"] == 65536
        assert measure.input_limit == 61440
        measure.require_current("What is PageIndex?")

    def test_question_measure_blocks_in_strict_mode(self):
        snapshot = _FakeSnapshot(
            {
                "model": "openai/deepseek-v4.1-flash-1017",
                "validation_mode": "strict",
            }
        )
        with pytest.raises(ContextCapacityError):
            question_measure(snapshot)

    def test_question_measure_still_blocks_explicit_broken_capacity_in_lenient_mode(self):
        snapshot = _FakeSnapshot(
            {
                "model": "openai/deepseek-v4.1-flash-1017",
                "validation_mode": "lenient",
                "model_capacity": {"max_input_tokens": 12000},
            }
        )
        with pytest.raises(ContextCapacityError):
            question_measure(snapshot)

    def test_summary_capacity_falls_back_in_lenient_and_blocks_in_strict(self):
        lenient_fits = summary_capacity(
            {
                "model": "openai/deepseek-v4.1-flash-1017",
                "validation_mode": "lenient",
            },
            custom_endpoint=True,
            base_url="https://gateway.example.com/v1",
        )
        assert lenient_fits([{"role": "user", "content": "Short summary request"}]) is True

        with pytest.raises(ContextCapacityError):
            summary_capacity(
                {
                    "model": "openai/deepseek-v4.1-flash-1017",
                    "validation_mode": "strict",
                },
                custom_endpoint=True,
                base_url="https://gateway.example.com/v1",
            )


class TestCitationVerifySerialization:
    def test_serialize_reading_assets_handles_mapping_proxy_and_bytes(self, tmp_path):
        from types import MappingProxyType

        from ultrakb.api_admin_router import _serialize_reading_assets
        from ultrakb.application.reading_assets import ReadingAssets

        assets = ReadingAssets(
            directory=tmp_path / "wiki" / "summaries",
            publication_id="pub-123",
            page="summaries/demo.md",
            images=MappingProxyType({"sources/fig1.png": b"\x89PNG"}),
        )
        encoded = _serialize_reading_assets(assets)
        assert encoded == {
            "publication_id": "pub-123",
            "page": "summaries/demo.md",
            "base_url": "ultrakb-knowledge://pub-123/summaries/",
            "images": ["sources/fig1.png"],
        }

    def test_citations_verify_endpoint_returns_json_with_reading_assets(
        self, tmp_path, monkeypatch
    ):
        from types import MappingProxyType

        from fastapi.testclient import TestClient

        from ultrakb import api_admin_router, config
        from ultrakb.api import create_app
        from ultrakb.application.knowledge_bases import initialize_kb
        from ultrakb.application.reading_assets import ReadingAssets

        monkeypatch.setattr(config, "GLOBAL_CONFIG_DIR", tmp_path / "cfg")
        monkeypatch.setattr(config, "GLOBAL_CONFIG_PATH", tmp_path / "cfg" / "global.yaml")
        monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
        kb_dir = tmp_path / "kb"
        initialize_kb(kb_dir, seed_environment=False)
        config.register_kb_alias("cite-kb", kb_dir)

        fake_assets = ReadingAssets(
            directory=kb_dir / "wiki" / "summaries",
            publication_id="pub-xyz",
            page="summaries/demo.md",
            images=MappingProxyType({"sources/a.png": b"\x00\x01"}),
        )
        monkeypatch.setattr(
            api_admin_router,
            "read_answer_reference",
            lambda _kb, _ref, historical_unknown=False: ("Verified body", "OK note", fake_assets),
        )
        with TestClient(create_app()) as client:
            resp = client.post(
                "/api/v1/admin/citations/verify",
                json={
                    "kb": "cite-kb",
                    "reference": {"path": "summaries/demo.md", "view_id": "legacy"},
                    "historical_unknown": True,
                },
            )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["content"] == "Verified body"
        assert data["note"] == "OK note"
        assert data["assets"] == {
            "publication_id": "pub-xyz",
            "page": "summaries/demo.md",
            "base_url": "ultrakb-knowledge://pub-xyz/summaries/",
            "images": ["sources/a.png"],
        }


class TestMaterializedParserSourceContract:
    def test_materialize_parsed_document_emits_page_unit_kind_for_chat_reader(self, tmp_path):
        import json

        from ultrakb.converter import _materialize_parsed_document
        from ultrakb.parsing.contracts import ParsedDocument, ParsedPage
        from ultrakb.source_pages import read_page_selection

        sources_dir = tmp_path / "sources"
        images_dir = sources_dir / "images" / "spec"
        sources_dir.mkdir(parents=True)
        images_dir.mkdir(parents=True)

        # Single-markdown fallback (e.g. .docx parsed by builtin_light with empty pages)
        parsed_unpaged = ParsedDocument(
            markdown="# Spec\n\nBody text.",
            pages=(),
            assets=(),
            layout_mode="structured_markdown",
            provider_id="builtin_light",
        )
        _materialize_parsed_document(
            parsed_unpaged,
            doc_name="spec_unpaged",
            sources_dir=sources_dir,
            images_dir=images_dir,
            config={},
            source_ext=".docx",
        )
        raw_unpaged = json.loads((sources_dir / "spec_unpaged.json").read_text(encoding="utf-8"))
        sel_unpaged = read_page_selection(raw_unpaged)
        assert sel_unpaged["unit_kind"] == "page"
        assert sel_unpaged["page_range"] == [1]

        # Multi-page parsed document (e.g. external PDF parser)
        parsed_paged = ParsedDocument(
            markdown="Page 1\n\nPage 2",
            pages=(
                ParsedPage(page_number=1, markdown="Page 1"),
                ParsedPage(page_number=2, markdown="Page 2"),
            ),
            assets=(),
            layout_mode="fixed_layout",
            provider_id="mineru_api",
        )
        _materialize_parsed_document(
            parsed_paged,
            doc_name="spec_paged",
            sources_dir=sources_dir,
            images_dir=images_dir,
            config={"pdf_limit": {"short_max_pages": 10, "source": "default"}},
            source_ext=".pdf",
        )
        raw_paged = json.loads((sources_dir / "spec_paged.json").read_text(encoding="utf-8"))
        sel_paged = read_page_selection(raw_paged)
        assert sel_paged["unit_kind"] == "page"
        assert sel_paged["page_range"] == [1, 2]
