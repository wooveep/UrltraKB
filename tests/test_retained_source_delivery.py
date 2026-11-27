"""Every original-reading route reports the retained processing state."""

from dataclasses import replace

import pytest
from processing_fixtures import source_processing_context
from test_answer_evidence_regression import selection
from verification_data import retain_document


@pytest.mark.parametrize("reader", ["lexical", "semantic"])
def test_search_delivers_retained_status_with_native_evidence(kb_dir, reader):
    from ultrakb.agent.evidence_search import search_originals
    from ultrakb.config_state import capture_config
    from ultrakb.context.knowledge import KnowledgeRetrieval
    from ultrakb.locks import kb_ingest_lock
    from ultrakb.model_tokenizer import question_measure

    path = "sources/operations.md"
    text = "The pump must stop before the inspection valve opens."
    retain_document(kb_dir, "operations.md", "operations", text)
    captured = selection(kb_dir)
    status = {
        "processing_status": "retained_before_reprocessing",
        "target_source_revision_id": "b" * 32,
        "interpretation": "Retained processing result; same-original reprocessing is unfinished.",
    }
    captured = replace(
        captured,
        views=(replace(captured.views[0], retained_source_status={path: status}),),
    )
    if reader == "lexical":
        result = search_originals(captured, ["pump"])
        assert result["status"] == "matches"
    else:
        executor = source_processing_context().executor
        with kb_ingest_lock(kb_dir / ".ultrakb"):
            executor.question_capacity = question_measure(capture_config(kb_dir))
        search = KnowledgeRetrieval(captured, executor)

        result = search.search("When may the inspection valve open?")
        assert result["status"] == "completed", result
        assert executor.calls == 0
        hit = result["hits"][0]
        assert text in hit["content"]
        assert hit["interpretation"] == status["interpretation"]
        cached = search.search("When may the inspection valve open?")
        assert cached["cache_hit"]
        assert executor.calls == 0
        assert cached["hits"][0]["coverage"] == "already_returned"
        assert cached["hits"][0]["source_revision_id"] == hit["source_revision_id"]

    context = result["hits"][0]["source_context"]
    assert all(context.get(k) == v for k, v in status.items())
    assert text in context["regions"][0]["nearby_original"]
