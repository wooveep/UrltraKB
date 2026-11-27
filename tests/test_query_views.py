"""Snapshot selection pins the actual readable source bytes for one question."""

import pytest
from application_llm_fixtures import real_application_model  # noqa: F401
from publication_fixtures import publish_rule


@pytest.fixture
def independent_documents(kb_dir):
    return [
        publish_rule(kb_dir, f"manual-{number}", fact)
        for number, fact in (("1", "TLS is required."), ("2", "TLS is forbidden."))
    ]


@pytest.mark.integration
def test_query_pins_a_revision_and_reports_later_knowledge_changes(kb_dir, independent_documents):
    from ultrakb.application.pages import read_page, save_page
    from ultrakb.application.query_views import (
        read_query_page,
        resolve_query_views,
        selection_current,
    )
    from ultrakb.application.views import view_scope

    first, _ = independent_documents
    scope = view_scope(kb_dir, first.units[0].view_id)
    summary = f"summaries/{first.units[0].doc_name}.md"
    selection = resolve_query_views(kb_dir, "What is the TLS rule?", scope=scope)
    page = read_page(kb_dir, summary, scope=scope)
    save_page(kb_dir, page.path, "A later manual correction.", version=page.version, scope=scope)
    assert "TLS is required." in read_query_page(selection, summary, view_id=scope.view_id)
    assert not selection_current(selection)
