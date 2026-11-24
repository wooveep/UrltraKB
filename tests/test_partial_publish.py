"""Tests for partial publish channel: deferred derived pages do not block document publication."""

from __future__ import annotations

import pytest

from ultrakb.agent.compile_delivery import publish_compile_results
from ultrakb.agent.compile_plan import CompilePlan, PlanGroup
from ultrakb.compilation_report import (
    CompilationIncomplete,
    CompileReport,
    collect_compile_report,
    compilation_attempt,
    report_compile_issue,
    report_deferred_page,
)
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.compile_outcomes import CompileOutcome, read_outcome
from ultrakb.storage.database import create_database, open_database
from ultrakb.storage.diagnostics_store import DiagnosticsStore
from ultrakb.storage.knowledge_preparation import prepare_revision
from ultrakb.storage.knowledge_store import KnowledgeStore
from ultrakb.validation_policy import ValidationMode, ValidationSeverity


def test_compile_report_require_complete_lenient_vs_strict():
    lenient = CompileReport(policy=ValidationMode.LENIENT)
    lenient.deferred_pages.append("entities/widget.md")
    lenient.require_complete()  # Single deferred page does not block in lenient mode

    lenient.unfinished.append("summary")
    with pytest.raises(CompilationIncomplete) as exc:
        lenient.require_complete()
    assert exc.value.unfinished == ("summary",)

    strict = CompileReport(policy=ValidationMode.STRICT)
    strict.deferred_pages.append("entities/widget.md")
    with pytest.raises(CompilationIncomplete) as strict_exc:
        strict.require_complete()
    assert "entities/widget.md" in strict_exc.value.unfinished


def test_publish_compile_results_isolates_single_page_failure_in_lenient_mode(kb_dir):
    wiki = kb_dir / "wiki"
    plan = CompilePlan(
        concepts=PlanGroup(
            create=[
                {"name": "alpha", "title": "Alpha"},
                {"name": "beta", "title": "Beta"},
            ]
        ),
        entities=PlanGroup(
            create=[
                {"name": "device", "title": "Device", "type": "product"},
            ]
        ),
    )

    with collect_compile_report(policy=ValidationMode.LENIENT) as report:
        publish_compile_results(
            wiki,
            "manual",
            plan,
            summary="Summary referencing [[concepts/alpha]] and [[entities/device]].",
            rewrite_summary=True,
            concept_results=[
                ("alpha", "# Alpha\n\nValid concept.", False, "Alpha brief"),
                RuntimeError("LLM timed out on beta"),
            ],
            entity_results=[
                ValueError("Entity JSON failed"),
            ],
        )
        # Lenient mode does not block publication when only derived pages are deferred
        report.require_complete()

    assert (wiki / "summaries/manual.md").is_file()
    assert (wiki / "concepts/alpha.md").is_file()
    assert not (wiki / "concepts/beta.md").exists()
    assert not (wiki / "entities/device.md").exists()
    assert report.unfinished == []
    assert report.deferred_pages == ["concepts/beta.md", "entities/device.md"]
    assert any(
        d.code == "page_deferred"
        and d.target_path == "concepts/beta.md"
        and d.severity is ValidationSeverity.SOFT_WARNING
        and d.recoverable is True
        for d in report.diagnostics
    )

    # Strict mode raises CompilationIncomplete when any derived page fails
    with (
        collect_compile_report(policy=ValidationMode.STRICT) as strict_report,
        pytest.raises(CompilationIncomplete),
    ):
        publish_compile_results(
            wiki,
            "manual-strict",
            plan,
            summary="Strict summary.",
            rewrite_summary=True,
            concept_results=[
                ("alpha", "# Alpha\n\nValid concept.", False, "Alpha brief"),
                RuntimeError("LLM timed out on beta"),
            ],
        )
        strict_report.require_complete()
    assert "concepts" in strict_report.unfinished


def test_compilation_attempt_propagates_diagnostics_and_deferred_pages():
    with collect_compile_report(policy=ValidationMode.LENIENT) as parent:
        with compilation_attempt() as child:
            report_deferred_page("concepts/missing.md", reason="单个概念页失败")
            assert child.policy is ValidationMode.LENIENT
    assert parent.deferred_pages == ["concepts/missing.md"]
    assert len(parent.diagnostics) == 1
    assert parent.diagnostics[0].target_path == "concepts/missing.md"

    with collect_compile_report(policy=ValidationMode.LENIENT) as parent_fail:
        with pytest.raises(CompilationIncomplete):
            with compilation_attempt():
                report_compile_issue("summary_failed", "summary")
    assert parent_fail.unfinished == ["summary"]


def test_compile_outcome_v1_v2_and_prepare_revision_allows_deferred_pages(tmp_path):
    # Backward compatibility with v1 serialized outcomes
    v1_payload = '{"schema_version":1,"quality_known":true,"quality":["ok"],"unfinished":[]}'
    v1 = CompileOutcome.model_validate_json(v1_payload)
    assert v1.schema_version == 1
    assert v1.deferred_pages == ()
    assert v1.partial is False
    assert v1.diagnostics_count == 0

    # v2 partial outcome
    v2 = CompileOutcome(
        schema_version=2,
        quality_known=True,
        quality=("partial_published",),
        unfinished=(),
        deferred_pages=("concepts/beta.md",),
        partial=True,
        diagnostics_count=2,
    )
    assert CompileOutcome.model_validate_json(v2.model_dump_json()) == v2

    # prepare_revision accepts deferred_pages when unfinished is empty
    root = tmp_path / "kb"
    identity = create_database(root)
    catalog = CatalogStore(root, identity)
    source_file = tmp_path / "note.md"
    source_file.write_text("# Note\n\nBody text.", encoding="utf-8")
    source_rev = catalog.admit(source_file, source_key="note")
    from ultrakb.processing_policy import classify_markdown_tokens

    processing = catalog.retain_processing(
        source_rev.revision_id,
        {"note.md": source_file},
        body_path="note.md",
        fingerprint="fp-1",
        operation_id="op-1",
        decision=classify_markdown_tokens(120),
    )
    unit = catalog.plan_unit(processing.processing_id, key="body", doc_name="note")
    store = KnowledgeStore(root, identity)

    files = {
        "index.md": b"# Index\n",
        "summaries/note.md": b"---\ntype: Summary\n---\n# Note\n\nSummary body.\n",
    }
    with open_database(root, expected=identity, read_only=True) as db:
        catalog_gen = db.connection.execute(
            "SELECT generation FROM ukb_catalog_state WHERE singleton = 1"
        ).fetchone()[0]
    prepared = prepare_revision(
        store,
        files,
        expected=None,
        view_id="legacy",
        index_revisions=(),
        unit_revisions=(unit.unit_revision_id,),
        compile_outcome=v2,
        refresh_generation=catalog_gen,
    )
    publication = store.publish(prepared)
    with open_database(root, expected=identity, read_only=True) as db:
        stored_outcome = read_outcome(db.connection, publication.revision_id)
    assert stored_outcome == v2

    # Blocking unfinished is still rejected by prepare_revision
    with pytest.raises(ValueError, match="complete compiler outcome"):
        prepare_revision(
            store,
            files,
            expected=publication.publication_id,
            view_id="legacy",
            index_revisions=(),
            unit_revisions=(unit.unit_revision_id,),
            compile_outcome=CompileOutcome(unfinished=("summary",)),
        )

    # Strict allow_partial=False rejects deferred_pages
    with pytest.raises(ValueError, match="complete compiler outcome"):
        prepare_revision(
            store,
            files,
            expected=publication.publication_id,
            view_id="legacy",
            index_revisions=(),
            unit_revisions=(unit.unit_revision_id,),
            compile_outcome=v2,
            allow_partial=False,
        )

    # Persisted deferred pages ledger works alongside partial publish
    diag_store = DiagnosticsStore(root, identity)
    diag_store.record_deferred_pages(
        source_rev.source_id,
        v2.deferred_pages,
        unit_id=unit.unit_id,
        unit_revision_id=unit.unit_revision_id,
    )
    pending = diag_store.list_deferred_pages(source_rev.source_id, status="pending")
    assert [p.page_path for p in pending] == ["concepts/beta.md"]
    assert diag_store.resolve_deferred_page(source_rev.source_id, "concepts/beta.md") is True
    assert diag_store.list_deferred_pages(source_rev.source_id, status="pending") == ()
