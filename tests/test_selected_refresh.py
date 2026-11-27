"""Refresh affected contributions without recompiling normally imported documents."""

import asyncio

import pytest
from application_llm_fixtures import real_application_model  # noqa: F401
from native_catalog_fixtures import processing_snapshot
from publication_fixtures import publish_rule


@pytest.mark.integration
def test_selected_refresh_reuses_current_summaries_without_model_work(kb_dir, monkeypatch):
    from ultrakb.application.refresh import refresh_selected_sources, refresh_status
    from ultrakb.application.views import published_scope

    problem = publish_rule(kb_dir, "problem", "Old operating rule.")
    normal = publish_rule(kb_dir, "normal", "Independent operating rule.")
    summary = f"summaries/{problem.units[0].doc_name}.md"
    normal_summary = f"summaries/{normal.units[0].doc_name}.md"
    normal_before = published_scope(kb_dir).knowledge.read(normal_summary)
    fixed = publish_rule(kb_dir, "problem", "Corrected operating rule.")
    assert fixed.source_id == problem.source_id
    scope = published_scope(kb_dir)
    assert summary in refresh_status(kb_dir, scope=scope)["needs_refresh"]
    accepted_summary = scope.knowledge.read(summary)
    retained = processing_snapshot(kb_dir)

    def forbidden(*args, **kwargs):
        raise AssertionError("Current summaries must not be recompiled or sent to a model")

    monkeypatch.setattr("ultrakb.agent.compiler.compile_short_doc", forbidden)
    monkeypatch.setattr("ultrakb.agent.compiler.compile_long_doc", forbidden)
    monkeypatch.setattr("litellm.completion", forbidden)
    monkeypatch.setattr("litellm.acompletion", forbidden)

    result = asyncio.run(
        refresh_selected_sources(kb_dir, [problem.source_id], scope=scope, page_paths=[summary])
    )

    assert result.status == "partial", result
    scope = published_scope(kb_dir)
    assert summary not in refresh_status(kb_dir, scope=scope)["needs_refresh"]
    assert scope.knowledge.read(summary) == accepted_summary
    assert scope.knowledge.read(normal_summary) == normal_before
    assert processing_snapshot(kb_dir, retained) == retained


@pytest.mark.integration
def test_selected_refresh_cannot_certify_a_manually_changed_summary(kb_dir):
    from ultrakb.application.pages import read_page, save_page
    from ultrakb.application.refresh import refresh_selected_sources, refresh_status
    from ultrakb.application.views import published_scope

    problem = publish_rule(kb_dir, "problem", "Old operating rule.")
    publish_rule(kb_dir, "problem", "Corrected operating rule.")
    summary = f"summaries/{problem.units[0].doc_name}.md"
    scope = published_scope(kb_dir)
    page = read_page(kb_dir, summary, scope=scope)
    save_page(
        kb_dir, page.path, "Manual statement needing review.", version=page.version, scope=scope
    )
    scope = published_scope(kb_dir)
    before = scope.knowledge.read(summary)
    reason = refresh_status(kb_dir, scope=scope)["needs_refresh"][summary]

    result = asyncio.run(refresh_selected_sources(kb_dir, [problem.source_id], scope=scope))

    assert result.status == "partial", result.message
    scope = published_scope(kb_dir)
    assert refresh_status(kb_dir, scope=scope)["needs_refresh"][summary] == reason
    assert scope.knowledge.read(summary) == before
