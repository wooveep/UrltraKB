"""Source changes retain evidence until an explicitly validated refresh replaces it."""

import pytest
from application_llm_fixtures import real_application_model  # noqa: F401
from native_catalog_fixtures import published_files
from publication_fixtures import publish_rule, write_rule_pdf

from ultrakb.application.views import published_scope, view_scope


@pytest.mark.integration
def test_withdrawal_marks_old_evidence_and_preserves_history(kb_dir, monkeypatch):
    from ultrakb.application.query_views import resolve_query_views
    from ultrakb.application.refresh import refresh_status
    from ultrakb.application.removal import preview_removal, remove_document
    from ultrakb.documents import read_document_source

    first = publish_rule(kb_dir, "install", "TLS is required.")
    summary = f"summaries/{first.units[0].doc_name}.md"
    scope = view_scope(kb_dir, first.units[0].view_id)
    historical = view_scope(
        kb_dir, scope.view_id, historical_revision=first.units[0].knowledge_revision_id
    )
    monkeypatch.setattr(
        "litellm.completion",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("Withdrawing a source must not call a model")
        ),
    )
    preview = preview_removal(kb_dir, first.source_id, scope=scope)
    removed = remove_document(kb_dir, first.source_id, version=preview.version, scope=scope)
    assert removed.status == "removed"
    scope = published_scope(kb_dir)
    status = refresh_status(kb_dir, scope=scope)
    reasons = status["needs_refresh"][summary]
    assert reasons[0]["source_revision_id"] == first.source_revision_id
    assert reasons[0]["kind"] == "withdrawn"
    [view] = resolve_query_views(kb_dir, "WinStack V1 TLS?", scope=scope).views
    assert view.validity == "needs_refresh" and status["effective_inputs"] == ()
    assert (
        "TLS is required."
        in read_document_source(kb_dir, first.source_id, scope=historical)["content"]
    )
    assert removed.retained


@pytest.mark.integration
def test_failed_update_keeps_old_body_with_pending_refresh(kb_dir, monkeypatch):
    from ultrakb.application.documents import import_document
    from ultrakb.application.query_views import resolve_query_views
    from ultrakb.application.refresh import refresh_status
    from ultrakb.config import LlmCredentialBundle
    from ultrakb.documents import read_document_source

    first = publish_rule(kb_dir, "install", "TLS is required.")
    summary = f"summaries/{first.units[0].doc_name}.md"
    write_rule_pdf(kb_dir / "install.pdf", "TLS is forbidden.")

    async def fail_summary_publication(*args, **kwargs):
        raise OSError("summary storage unavailable")

    monkeypatch.setattr("ultrakb.agent.compiler.compile_short_doc", fail_summary_publication)

    failed = import_document(
        kb_dir,
        kb_dir / "install.pdf",
        bundle=LlmCredentialBundle(api_key="offline-test-key", base_url="http://127.0.0.1:1/v1"),
    )
    scope = view_scope(kb_dir, first.units[0].view_id)
    assert failed.status == "blocked" and failed.units[0].error_type == "OSError", failed
    assert refresh_status(kb_dir, scope=scope)["needs_refresh"][summary]
    [view] = resolve_query_views(kb_dir, "WinStack V1 TLS?", scope=scope).views
    assert view.validity == "needs_refresh"
    assert "TLS is required." in read_document_source(kb_dir, first.source_id)["content"]
    import asyncio

    from ultrakb.application.refresh import refresh_knowledge_view

    before = refresh_status(kb_dir, scope=scope)
    assert asyncio.run(refresh_knowledge_view(kb_dir, scope=scope)).status == "blocked"
    assert refresh_status(kb_dir, scope=scope) == before


@pytest.mark.integration
def test_refresh_retires_pages_without_sources_and_keeps_a_snapshot(kb_dir, monkeypatch):
    import asyncio

    from ultrakb.application.pages import read_page
    from ultrakb.application.refresh import refresh_knowledge_view, refresh_status
    from ultrakb.application.removal import remove_document

    first = publish_rule(kb_dir, "install", "TLS is required.")
    summary = f"summaries/{first.units[0].doc_name}.md"
    scope = view_scope(kb_dir, first.units[0].view_id)
    history = view_scope(
        kb_dir, scope.view_id, historical_revision=first.units[0].knowledge_revision_id
    )
    remove_document(kb_dir, first.source_id, scope=scope)
    monkeypatch.setattr(
        "litellm.completion",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("No source means no model call")),
    )
    result = asyncio.run(refresh_knowledge_view(kb_dir, scope=published_scope(kb_dir)))
    assert result.status == "completed"
    assert summary not in published_files(kb_dir)
    assert "TLS is required." in read_page(kb_dir, summary, scope=history).content
    scope = published_scope(kb_dir)
    assert refresh_status(kb_dir, scope=scope)["needs_refresh"] == {}
    from ultrakb.application.knowledge_history import history_pages
    from ultrakb.application.refresh import list_knowledge_history

    history = list_knowledge_history(kb_dir, scope=scope)
    initial = next(
        row
        for row in history
        if row["knowledge_revision_id"] == first.units[0].knowledge_revision_id
    )
    assert summary in history_pages(kb_dir, initial["knowledge_revision_id"], scope=scope)


@pytest.mark.integration
def test_reader_reports_pending_evidence_and_historical_status(kb_dir, monkeypatch):
    from ultrakb.application.pages import read_page
    from ultrakb.application.query_views import read_query_page, resolve_query_views
    from ultrakb.application.removal import remove_document

    first = publish_rule(kb_dir, "install", "TLS is required.")
    summary = f"summaries/{first.units[0].doc_name}.md"
    scope = view_scope(kb_dir, first.units[0].view_id)
    history = view_scope(
        kb_dir, scope.view_id, historical_revision=first.units[0].knowledge_revision_id
    )
    remove_document(kb_dir, first.source_id, scope=scope)
    page = read_page(kb_dir, summary)
    assert page.validity == "needs_refresh"
    assert page.source_revision_ids == (first.source_revision_id,)
    assert read_page(kb_dir, summary, scope=history).validity == "historical"
    selection = resolve_query_views(kb_dir, "WinStack V1", scope=history)
    assert "historical" in read_query_page(selection, summary, view_id=scope.view_id)


@pytest.mark.integration
def test_confirming_empty_contribution_requires_current_source(kb_dir, monkeypatch):
    import asyncio

    from native_catalog_fixtures import read_source

    from ultrakb.application.refresh import (
        confirm_empty_source,
        refresh_knowledge_view,
        refresh_status,
    )

    first = publish_rule(kb_dir, "install", "TLS is required.")
    summary = f"summaries/{first.units[0].doc_name}.md"
    scope = view_scope(kb_dir, first.units[0].view_id)
    generation = read_source(kb_dir, first.source_id).generation
    result = confirm_empty_source(kb_dir, first.source_id, generation=generation)
    assert result.status == "completed"
    assert refresh_status(kb_dir, scope=scope)["needs_refresh"][summary][0]["kind"] == "empty"
    replay = confirm_empty_source(kb_dir, first.source_id, generation=generation)
    assert replay.status == "completed" and replay.publication_id == result.publication_id
    assert (
        confirm_empty_source(kb_dir, first.source_id, generation=generation - 1).status
        == "conflict"
    )
    assert (
        asyncio.run(refresh_knowledge_view(kb_dir, scope=published_scope(kb_dir))).status
        == "completed"
    )
    assert summary not in published_files(kb_dir)


def test_refresh_uses_only_the_remaining_sources(kb_dir, monkeypatch, live_llm):
    import asyncio

    from ultrakb.application.query_views import read_query_page, resolve_query_views
    from ultrakb.application.refresh import refresh_knowledge_view, refresh_status
    from ultrakb.application.removal import remove_document

    first = publish_rule(kb_dir, "install", "TLS is required.")
    second = publish_rule(
        kb_dir,
        "operate",
        "Port 443 is open.",
    )
    scope = view_scope(kb_dir, first.units[0].view_id)
    remove_document(kb_dir, first.source_id, scope=scope)
    scope = published_scope(kb_dir)
    before = len(live_llm.calls)

    result = asyncio.run(refresh_knowledge_view(kb_dir, scope=scope))
    assert result.status == "completed", result.message
    prompts = str([call["messages"] for call in live_llm.calls[before:]])
    assert len(live_llm.calls) > before and "TLS is required" not in prompts
    scope = published_scope(kb_dir)
    selection = resolve_query_views(kb_dir, "WinStack V1 ports?", scope=scope)
    assert "Port 443 is open" in read_query_page(
        selection, f"summaries/{second.units[0].doc_name}.md", view_id=scope.view_id
    )
    assert selection.views[0].source_revision_ids == (second.source_revision_id,)
    assert refresh_status(kb_dir, scope=scope)["needs_refresh"] == {}


@pytest.mark.integration
def test_refresh_protects_manual_pages_until_the_saved_diff_is_accepted(kb_dir, monkeypatch):
    import asyncio

    from ultrakb.application.pages import read_page, save_page
    from ultrakb.application.refresh import (
        accept_refresh_proposal,
        read_refresh_proposal,
        refresh_knowledge_view,
        refresh_status,
    )
    from ultrakb.application.removal import remove_document

    first = publish_rule(kb_dir, "install", "TLS is required.")
    summary = f"summaries/{first.units[0].doc_name}.md"
    scope = view_scope(kb_dir, first.units[0].view_id)
    page = read_page(kb_dir, summary, scope=scope)
    save_page(
        kb_dir, page.path, "Human-reviewed connection policy.", version=page.version, scope=scope
    )
    remove_document(kb_dir, first.source_id)
    scope = published_scope(kb_dir)
    result = asyncio.run(refresh_knowledge_view(kb_dir, scope=scope))
    assert result.status == "awaiting_confirmation"
    proposal = read_refresh_proposal(kb_dir, result.proposal_id, scope=scope)
    assert "Human-reviewed connection policy" in proposal["diff"]
    assert refresh_status(kb_dir, scope=scope)["needs_refresh"]
    accepted = accept_refresh_proposal(
        kb_dir, result.proposal_id, version=proposal["version"], scope=scope
    )
    assert accepted.status == "completed"
    assert summary not in published_files(kb_dir)
    assert not refresh_status(kb_dir, scope=published_scope(kb_dir))["needs_refresh"]


@pytest.mark.integration
def test_failed_refresh_preserves_the_old_result_and_reasons(kb_dir, monkeypatch):
    import asyncio

    from ultrakb.application.refresh import refresh_knowledge_view, refresh_status
    from ultrakb.application.removal import remove_document

    first = publish_rule(kb_dir, "install", "TLS is required.")
    summary = f"summaries/{first.units[0].doc_name}.md"
    publish_rule(
        kb_dir,
        "operate",
        "Port 443 is open.",
    )
    scope = view_scope(kb_dir, first.units[0].view_id)
    remove_document(kb_dir, first.source_id, scope=scope)
    scope = published_scope(kb_dir)
    before = refresh_status(kb_dir, scope=scope)

    async def fail_summary_publication(*args, **kwargs):
        raise OSError("summary storage unavailable")

    monkeypatch.setattr("ultrakb.agent.compiler.compile_short_doc", fail_summary_publication)
    result = asyncio.run(refresh_knowledge_view(kb_dir, scope=scope))
    assert result.status == "failed"
    assert refresh_status(kb_dir, scope=scope) == before
    assert "TLS is required" in published_scope(kb_dir).knowledge.read(summary).decode()


@pytest.mark.integration
def test_late_refresh_acceptance_cannot_clear_new_reasons(kb_dir, monkeypatch):
    import asyncio

    from native_catalog_fixtures import read_source
    from processing_fixtures import source_processing_context

    from ultrakb.application.documents import import_document
    from ultrakb.application.pages import read_page, save_page
    from ultrakb.application.refresh import (
        accept_refresh_proposal,
        confirm_empty_source,
        read_refresh_proposal,
        refresh_knowledge_view,
        refresh_status,
    )

    first = publish_rule(kb_dir, "install", "TLS is required.")
    summary = f"summaries/{first.units[0].doc_name}.md"
    scope = view_scope(kb_dir, first.units[0].view_id)
    page = read_page(kb_dir, summary, scope=scope)
    save_page(kb_dir, page.path, "Human policy", version=page.version, scope=scope)
    generation = read_source(kb_dir, first.source_id).generation
    confirm_empty_source(kb_dir, first.source_id, generation=generation)
    scope = published_scope(kb_dir)
    result = asyncio.run(refresh_knowledge_view(kb_dir, scope=scope))
    assert result.status == "awaiting_confirmation", result
    proposal = read_refresh_proposal(kb_dir, result.proposal_id, scope=scope)
    path = kb_dir / "install.pdf"
    write_rule_pdf(path, "TLS is now optional.")
    replacement = import_document(kb_dir, path, context=source_processing_context())
    assert replacement.status == "blocked" and replacement.source_id == first.source_id
    scope = published_scope(kb_dir)
    newer = refresh_status(kb_dir, scope=scope)
    assert (
        newer["needs_refresh"][summary][0]["target_revision_id"] == replacement.source_revision_id
    )
    accepted = accept_refresh_proposal(
        kb_dir, result.proposal_id, version=proposal["version"], scope=scope
    )
    assert accepted.status == "conflict"
    assert refresh_status(kb_dir, scope=scope) == newer


@pytest.mark.integration
@pytest.mark.parametrize("entrypoint", ["cli", "api", "worker"])
def test_withdraw_and_refresh_are_available_in_each_adapter(kb_dir, monkeypatch, entrypoint):
    from ultrakb.application.refresh import refresh_status

    first = publish_rule(kb_dir, "install", "TLS is required.")
    summary = f"summaries/{first.units[0].doc_name}.md"
    scope = view_scope(kb_dir, first.units[0].view_id)
    if entrypoint == "cli":
        from click.testing import CliRunner

        from ultrakb.cli import cli

        prefix = [
            "--kb-dir",
            str(kb_dir),
        ]
        removed = CliRunner().invoke(cli, [*prefix, "remove", first.source_id, "--yes"])
        assert removed.exit_code == 0, removed.output
        assert refresh_status(kb_dir, scope=scope)["needs_refresh"]
        refreshed = CliRunner().invoke(cli, [*prefix, "refresh", "run"])
        assert refreshed.exit_code == 0, refreshed.output
        assert '"completed"' in refreshed.output
    elif entrypoint == "api":
        from fastapi.testclient import TestClient

        from ultrakb.api import create_app
        from ultrakb.config import register_kb_alias

        register_kb_alias("refresh-test", kb_dir)
        monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
        with TestClient(create_app()) as client:
            removed = client.post(
                "/api/v1/remove",
                json={
                    "kb": "refresh-test",
                    "identifier": first.source_id,
                    "view_id": scope.view_id,
                },
            )
            assert removed.status_code == 200 and removed.json()["status"] == "removed", (
                removed.text
            )
            refreshed = client.post("/api/v1/refresh", json={"kb": "refresh-test"})
            assert refreshed.status_code == 200 and refreshed.json()["status"] == "completed", (
                refreshed.text
            )
    else:
        from ultrakb.application.removal import preview_removal
        from ultrakb.runtime.requests import RefreshKnowledge, RemoveDocument
        from ultrakb.runtime.tasks import TaskManager

        preview = preview_removal(kb_dir, first.source_id, scope=scope)
        manager = TaskManager(history_dir=kb_dir / "task-history")
        try:
            task = manager.submit(
                kb_dir,
                [
                    RemoveDocument(first.source_id, preview.version, view_id=scope.view_id),
                    RefreshKnowledge(),
                ],
            )
            assert manager.wait(task, timeout=20).state == "completed"
        finally:
            manager.shutdown()
    assert summary not in published_files(kb_dir)
    assert refresh_status(kb_dir, scope=published_scope(kb_dir))["needs_refresh"] == {}


@pytest.mark.integration
def test_unchanged_pending_page_keeps_its_old_input_revision(kb_dir):
    from publication_fixtures import publish_document

    from ultrakb.application.pages import read_page
    from ultrakb.config import LlmCredentialBundle

    install = kb_dir / "install.pdf"
    write_rule_pdf(install, "TLS is required.")
    first = publish_document(
        kb_dir,
        install,
        "TLS is required.",
        bundle=LlmCredentialBundle(),
        shared_body="Require TLS for maintenance.",
    )
    path = kb_dir / "operate.pdf"
    write_rule_pdf(path, "Port 443 is open.")
    second = publish_document(
        kb_dir,
        path,
        "Port 443 is open.",
        bundle=LlmCredentialBundle(),
        shared_body="Require TLS for connections on port 443.",
        shared_sources=[f"summaries/{first.units[0].doc_name}.md"],
    )
    original = read_page(kb_dir, "concepts/shared.md")
    updated = publish_rule(kb_dir, "install", "TLS is optional.")
    assert (
        updated.source_id == first.source_id
        and updated.source_revision_id != first.source_revision_id
    )
    page = read_page(kb_dir, original.path)
    assert page.content == original.content
    assert page.validity == "needs_refresh"
    assert set(page.source_revision_ids) == {first.source_revision_id, second.source_revision_id}
