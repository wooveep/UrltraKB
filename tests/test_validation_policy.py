"""Tests for Release 2.0.0 three-tier validation policy (lenient default vs strict switch)."""

from __future__ import annotations

import json

import pytest

from ultrakb import config
from ultrakb.agent.compile_capacity import CompileCapacity, compile_capacity
from ultrakb.agent.compile_plan import CompilePlanError, normalize_plan, parse_compile_plan
from ultrakb.agent.link_registry import FrozenLinkRegistry, LinkTarget
from ultrakb.agent.page_delivery import validate_page_delivery
from ultrakb.agent.page_response import PageResponseError, parse_page, parse_summary
from ultrakb.agent.page_updates import PageUpdate, UnchangedPage
from ultrakb.agent.summary_protocol import SECTIONED_SUMMARY
from ultrakb.application import model_connections
from ultrakb.application.settings import apply_global_config_patch
from ultrakb.application.settings_data import GlobalConfigPatchRequest
from ultrakb.compilation_report import collect_compile_report
from ultrakb.config import LlmCredentialBundle
from ultrakb.config_state import capture_config
from ultrakb.llm_execution import CompletionExecutor, RoleBindings
from ultrakb.model_tokenizer import ContextCapacityError
from ultrakb.validation_policy import ValidationMode, ValidationSeverity


def test_compile_plan_lenient_repairs_and_discards_malformed_items_while_strict_rejects():
    raw_plan = {
        "concepts": {
            "create": [
                {"name": "existing-concept", "title": "Existing", "extra_field": 123},
                {"name": "brand-new", "title": "Brand New", "extra": True},
                {"bad": "missing name"},
                42,
            ],
            "update": [
                {"name": "not-yet-existing", "title": "Missing Target"},
            ],
            "related": ["existing-concept", "nonexistent-target"],
        },
        "entities": {
            "create": [
                {"name": "widget", "type": "invented_type", "title": "Widget"},
            ],
            "related": ["ghost-entity"],
        },
        "unexpected_top_key": "ignored in lenient",
    }
    existing = {"concepts": {"existing-concept"}, "entities": set()}
    entity_types = frozenset({"product", "other"})

    with collect_compile_report(policy=ValidationMode.LENIENT) as report:
        plan = normalize_plan(
            raw_plan,
            existing=existing,
            entity_types=entity_types,
            sanitize=lambda s: s.strip().lower(),
            policy=ValidationMode.LENIENT,
        )

    assert [c["name"] for c in plan.concepts.create] == ["brand-new", "not-yet-existing"]
    assert [c["name"] for c in plan.concepts.update] == ["existing-concept"]
    assert (
        plan.concepts.related == []
    )  # existing-concept already seen in update; nonexistent dropped
    assert plan.entities.create == [{"name": "widget", "title": "Widget", "type": "other"}]
    assert plan.entities.related == []
    codes = {item.code for item in report.diagnostics}
    assert "plan_extra_keys_ignored" in codes
    assert "plan_action_repaired" in codes
    assert "plan_entity_type_fallback" in codes
    assert "plan_related_missing_dropped" in codes
    assert "plan_item_discarded" in codes

    with pytest.raises(ValueError):
        normalize_plan(
            raw_plan,
            existing=existing,
            entity_types=entity_types,
            sanitize=lambda s: s.strip().lower(),
            policy=ValidationMode.STRICT,
        )


def test_parse_compile_plan_strips_code_fence_and_repairs_json_in_lenient_mode():
    fenced = '```json\n{"concepts": {"create": [{"name": "alpha", "title": "Alpha",}]},}\n```'
    with collect_compile_report(policy=ValidationMode.LENIENT) as report:
        plan = parse_compile_plan(
            fenced,
            json.loads,
            existing={"concepts": set(), "entities": set()},
            entity_types=frozenset({"other"}),
            sanitize=str.lower,
            policy=ValidationMode.LENIENT,
        )
    assert [c["name"] for c in plan.concepts.create] == ["alpha"]
    assert any(d.code == "plan_json_repaired" for d in report.diagnostics)

    with pytest.raises(CompilePlanError):
        parse_compile_plan(
            fenced,
            json.loads,
            existing={"concepts": set(), "entities": set()},
            entity_types=frozenset({"other"}),
            sanitize=str.lower,
            policy=ValidationMode.STRICT,
        )


def test_summary_and_page_response_lenient_repair_and_plaintext_fallback():
    fenced_summary = (
        '```json\n{"description": "Doc", "extra": 1, '
        '"sections": [{"id": "s1", "content": "Key finding.", "unknown": true}]}\n```'
    )
    with collect_compile_report(policy=ValidationMode.LENIENT) as report:
        parsed = parse_summary(fenced_summary, ("s1",), policy=ValidationMode.LENIENT)
    assert parsed["description"] == "Doc"
    assert parsed["sections"] == [{"id": "s1", "content": "Key finding."}]
    assert any(d.code == "summary_code_fence_stripped" for d in report.diagnostics)

    # Plain-text fallback when JSON completely fails
    with collect_compile_report(policy=ValidationMode.LENIENT) as fallback_report:
        fallback = parse_summary(
            "# Summary Heading\n\nPlain markdown body without JSON.",
            ("s1",),
            policy=ValidationMode.LENIENT,
        )
    assert fallback["description"] == "Summary Heading"
    assert "Plain markdown body" in fallback["sections"][0]["content"]
    assert any(
        d.code == "summary_plaintext_fallback" and d.severity is ValidationSeverity.SOFT_WARNING
        for d in fallback_report.diagnostics
    )

    with pytest.raises(PageResponseError):
        parse_summary(
            "# Summary Heading\n\nPlain markdown body.",
            ("s1",),
            policy=ValidationMode.STRICT,
        )

    # SummaryProtocol.validate directly enforces strict vs lenient
    with pytest.raises(ValueError):
        SECTIONED_SUMMARY.validate(
            {"description": "Doc", "extra": 1, "sections": [{"id": "s1", "content": "Ok"}]},
            ("s1",),
            policy=ValidationMode.STRICT,
        )

    # Page response plain-text fallback & strict rejection
    with collect_compile_report(policy=ValidationMode.LENIENT) as page_report:
        page_fallback = parse_page(
            "Plain markdown concept content.",
            policy=ValidationMode.LENIENT,
        )
    assert page_fallback["content"] == "Plain markdown concept content."
    assert any(d.code == "page_plaintext_fallback" for d in page_report.diagnostics)

    with pytest.raises(PageResponseError):
        parse_page("Plain markdown concept content.", strict=True, policy=ValidationMode.STRICT)


def test_link_registry_strips_ghost_and_ambiguous_links_in_lenient_mode():
    registry = FrozenLinkRegistry(
        [
            LinkTarget("concepts/cache", names=("Cache",)),
            LinkTarget("entities/cache", names=("Cache",)),
            LinkTarget("concepts/valid-target", names=("Valid Target",)),
        ]
    )
    content = "See [[Valid Target]], [[Cache]], and [[Missing Concept|custom label]]."
    with collect_compile_report(policy=ValidationMode.LENIENT) as report:
        rendered = registry.render(content, policy=ValidationMode.LENIENT)
    assert rendered == "See [[concepts/valid-target]], Cache, and custom label."
    assert "ghost_wikilinks_stripped" in report.quality
    assert any(
        d.code == "ghost_wikilinks_stripped" and d.severity is ValidationSeverity.AUTO_REPAIRED
        for d in report.diagnostics
    )

    with pytest.raises(PageResponseError) as exc:
        registry.render(content, policy=ValidationMode.STRICT)
    assert exc.value.code in {"page_link_unresolved", "page_link_ambiguous"}


def test_page_updates_lenient_preserves_human_body_and_appends_new_section():
    original = (
        "---\ntype: Concept\ndescription: Valve\n---\n"
        "# Valve\n\nHuman annotation: keep this verbatim.\n"
    )
    update = PageUpdate(original, preserved_fragments=("Human annotation: keep this verbatim.",))

    # Malformed block-edit that tries to delete/omit human content triggers safe append fallback
    bad_edit = json.dumps(
        {
            "base_sha256": update.digest,
            "edits": [
                {
                    "block_id": "b2",
                    "operation": "replace",
                    "content": "New measured pressure is 42 bar.",
                }
            ],
        }
    )
    with collect_compile_report(policy=ValidationMode.LENIENT) as report:
        merged = update.apply(
            bad_edit,
            current=original,
            policy=ValidationMode.LENIENT,
            source_label="manual-v2",
        )
    assert not isinstance(merged, UnchangedPage)
    assert "Human annotation: keep this verbatim." in merged["content"]
    assert "## 补充来源（manual-v2）" in merged["content"]
    assert "New measured pressure is 42 bar." in merged["content"]
    assert any(d.code == "page_update_safe_append_fallback" for d in report.diagnostics)

    # Concurrent human edit on disk is still rejected even in lenient mode
    with pytest.raises(PageResponseError, match="page_update_stale"):
        update.apply(
            bad_edit, current=original + "\nEdited externally.", policy=ValidationMode.LENIENT
        )

    # Strict mode still raises page_manual_content_removed
    with pytest.raises(PageResponseError, match="page_manual_content_removed"):
        update.apply(bad_edit, current=original, policy=ValidationMode.STRICT)

    # validate_page_delivery respects lenient mode for invalid covered_ranges
    raw_page = json.dumps({"description": "Page", "content": "Supported fact."})
    with collect_compile_report(policy=ValidationMode.LENIENT) as delivery_report:
        delivered = validate_page_delivery(
            raw_page,
            expected_coverage=("r1", "r2"),
            policy=ValidationMode.LENIENT,
        )
    assert json.loads(delivered)["covered_ranges"] == ["r1", "r2"]
    assert any(d.code == "coverage_ranges_repaired" for d in delivery_report.diagnostics)


def test_compile_capacity_and_model_connections_lenient_vs_strict(tmp_path, monkeypatch):
    # Unknown custom endpoint falls back to conservative default window in lenient mode
    executor = CompletionExecutor(
        RoleBindings(
            "custom/unknown-local-model",
            LlmCredentialBundle(api_key="test-key", base_url="http://127.0.0.1:9999/v1"),
        )
    )
    with collect_compile_report(policy=ValidationMode.LENIENT) as report:
        cap = CompileCapacity(
            executor,
            None,
            policy=ValidationMode.LENIENT,
            conservative_context_window=131_072,
        )
    assert cap.measure is not None
    assert cap.measure.policy["context_window_tokens"] == 131_072
    assert cap([{"role": "user", "content": "Hello"}]) is True
    assert any(
        d.code == "capacity_conservative_default" and d.severity is ValidationSeverity.SOFT_WARNING
        for d in report.diagnostics
    )

    # Strict mode raises ContextCapacityError when capacity is unknown
    strict_executor = CompletionExecutor(
        RoleBindings(
            "custom/unknown-local-model",
            LlmCredentialBundle(api_key="test-key", base_url="http://127.0.0.1:9999/v1"),
        )
    )
    strict_cap = CompileCapacity(strict_executor, None, policy=ValidationMode.STRICT)
    with pytest.raises(ContextCapacityError):
        strict_cap([{"role": "user", "content": "Hello"}])

    # compile_capacity helper honors KB config and lenient fallback
    from ultrakb.application.knowledge_bases import initialize_kb

    root = tmp_path / "global"
    monkeypatch.setattr(config, "GLOBAL_CONFIG_DIR", root)
    monkeypatch.setattr(config, "GLOBAL_CONFIG_PATH", root / "global.yaml")
    apply_global_config_patch(
        GlobalConfigPatchRequest(
            config={"model": "custom/unknown-model"},
            api_key="test-key",
            openai_api_base="http://127.0.0.1:9999/v1",
        )
    )
    kb = tmp_path / "kb"
    initialize_kb(kb, seed_environment=False)

    with collect_compile_report(policy=ValidationMode.LENIENT) as cap_report:
        resolved_cap = compile_capacity(
            kb,
            "custom/unknown-model",
            LlmCredentialBundle(api_key="test-key", base_url="http://127.0.0.1:9999/v1"),
            policy=ValidationMode.LENIENT,
            conservative_context_window=65_536,
        )
    assert resolved_cap.measure is not None
    assert any(d.code == "capacity_conservative_default" for d in cap_report.diagnostics)

    # Unverified desktop connection: lenient emits soft warning without raising ConnectionRequired
    snapshot = capture_config(kb)
    with collect_compile_report(policy=ValidationMode.LENIENT) as conn_report:
        warning = model_connections.require_verified_connection(
            snapshot, policy=ValidationMode.LENIENT
        )
    assert warning is not None
    assert warning.code == "connection_unverified"
    assert warning.severity is ValidationSeverity.SOFT_WARNING
    assert any(d.code == "connection_unverified" for d in conn_report.diagnostics)

    # Strict mode still raises ConnectionRequired
    with pytest.raises(model_connections.ConnectionRequired):
        model_connections.require_verified_connection(snapshot, policy=ValidationMode.STRICT)
