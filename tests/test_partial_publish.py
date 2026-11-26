"""Tests for partial publish channel: deferred derived pages do not block document publication."""

from __future__ import annotations

import json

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


@pytest.mark.integration
@pytest.mark.parametrize("legacy_checkpoint", [False, True])
@pytest.mark.parametrize("resume_pending", [False, True])
def test_retry_publishes_only_the_selected_deferred_page(
    kb_dir, tmp_path, monkeypatch, legacy_checkpoint, resume_pending
):
    from ultrakb import frontmatter
    from ultrakb.agent import compiler
    from ultrakb.application.diagnostics import plan_source_page_retry
    from ultrakb.application.documents import import_document
    from ultrakb.application.pending import claim_pending_job, run_pending_job
    from ultrakb.application.source_retry import RetryTargetChanged, retry_source
    from ultrakb.application.views import published_scope
    from ultrakb.config import LlmCredentialBundle
    from ultrakb.storage.checkpoint_store import CompileWork
    from ultrakb.storage.pending_store import PendingStore

    plans = []
    calls = []
    fail = {"concepts/beta.md", "concepts/gamma.md"}
    plan = {
        "concepts": {
            "create": [{"name": name} for name in ["alpha", "beta", "gamma"]],
            "update": [],
            "related": [],
        },
        "entities": {"create": [], "update": [], "related": []},
    }

    def plan_reply(*args, **kwargs):
        plans.append(1)
        assert len(plans) == 1, "Retry must use the accepted plan"
        return json.dumps(plan)

    class Creation:
        missing = 1

        def __init__(self, path):
            self.path = path

        async def generate(self):
            calls.append(self.path)
            if self.path in fail:
                raise ValueError("One deferred page")
            return {"description": self.path, "content": f"Knowledge for {self.path}"}

    async def first_compile(doc_name, path, root, model, *, max_concurrency, bundle, scope):
        await compiler._compile_concepts(
            scope.wiki_dir,
            root,
            model,
            {"role": "system", "content": "Compile from the retained source."},
            {"role": "user", "content": path.read_text(encoding="utf-8")},
            "Existing summary body.",
            doc_name,
            max_concurrency,
            rewrite_summary=True,
            bundle=bundle,
        )

    monkeypatch.setattr(compiler, "_llm_call", plan_reply)
    monkeypatch.setattr(
        "ultrakb.agent.create_generation.prepare_page_creation",
        lambda *, page, **kwargs: Creation(page),
    )
    monkeypatch.setattr(compiler, "compile_short_doc", first_compile)
    if legacy_checkpoint:
        save = CompileWork.save

        def save_legacy(checkpoints, key, *args, **kwargs):
            if key != "resolved-plan":
                return save(checkpoints, key, *args, **kwargs)

        monkeypatch.setattr(CompileWork, "save", save_legacy)
    path = tmp_path / "retry-source.md"
    path.write_text("# Test source\n\nAlpha, beta and gamma are distinct.", encoding="utf-8")
    first = import_document(kb_dir, path, bundle=LlmCredentialBundle(api_key="synthetic-test-key"))
    assert first.status == "added", first
    base = published_scope(kb_dir).knowledge
    existing = base.read("concepts/alpha.md")
    summary_path = next(path for path in base.files() if path.startswith("summaries/"))
    summary = frontmatter.split(base.read(summary_path).decode())[1]
    diagnostics = DiagnosticsStore(kb_dir, base.identity)
    assert {item.page_path for item in diagnostics.list_deferred_pages(first.source_id)} == fail
    selected = plan_source_page_retry(kb_dir, first.source_id, page_paths=["concepts/beta.md"])
    assert selected.mode == "retry_deferred_pages"
    assert selected.source_revision_id == first.source_revision_id
    assert selected.deferred_unit_revisions == (
        ("concepts/beta.md", first.units[0].target_revision_id),
    )
    monkeypatch.setattr(
        "ultrakb.application.storage_recompilation.target_fingerprint",
        lambda *args, **kwargs: pytest.fail("A selected page retry must not scan the catalog"),
    )

    calls.clear()
    blocked = retry_source(kb_dir, first.source_id, deferred_page_paths=selected.page_paths)
    assert blocked.status == "blocked", blocked
    assert calls == ["concepts/beta.md"]
    assert published_scope(kb_dir).knowledge.publication_id == base.publication_id

    calls.clear()
    fail.remove("concepts/beta.md")
    if resume_pending:

        def interrupt_claim(*args, **kwargs):
            raise RuntimeError("Simulated interruption after durable enqueue")

        with monkeypatch.context() as interrupted:
            interrupted.setattr(PendingStore, "claim", interrupt_claim)
            receipt = retry_source(kb_dir, first.source_id, deferred_page_paths=selected.page_paths)
        assert receipt.status == "blocked" and calls == []
        delivery = claim_pending_job(kb_dir)
        assert delivery is not None
        outcome = run_pending_job(kb_dir, delivery["id"], delivery["dispatch_id"])
        assert outcome["status"] == "completed", outcome
        assert outcome["result"]["status"] == "partial", outcome
    else:
        retried = retry_source(kb_dir, first.source_id, deferred_page_paths=selected.page_paths)
        assert retried.status == "partial", retried
    assert calls == ["concepts/beta.md"]
    current = published_scope(kb_dir).knowledge
    assert current.publication_id != base.publication_id
    assert current.read("concepts/alpha.md") == existing
    retried_summary = frontmatter.split(current.read(summary_path).decode())[1]
    assert (
        retried_summary.partition("## Related Concepts")[0]
        == summary.partition("## Related Concepts")[0]
    )
    assert "[[concepts/beta]]" in retried_summary
    assert b"Knowledge for concepts/beta.md" in current.read("concepts/beta.md")
    assert "concepts/gamma.md" not in current.files()
    assert {
        item.page_path: item.status
        for item in diagnostics.list_deferred_pages(first.source_id, status=None)
    } == {"concepts/beta.md": "resolved", "concepts/gamma.md": "pending"}
    assert (
        plan_source_page_retry(kb_dir, first.source_id, page_paths=selected.page_paths).mode
        == "retry_deferred_pages"
    )
    calls.clear()
    repeated = retry_source(kb_dir, first.source_id, deferred_page_paths=selected.page_paths)
    assert repeated.status == "skipped", repeated
    assert calls == []

    if not resume_pending and not legacy_checkpoint:
        selected = plan_source_page_retry(kb_dir, first.source_id, page_paths=["concepts/gamma.md"])
        monkeypatch.setattr(compiler, "_llm_call", lambda *args, **kwargs: json.dumps(plan))
        path.write_text("# Revised source\n\nNew evidence for gamma.", encoding="utf-8")
        newer = import_document(
            kb_dir, path, bundle=LlmCredentialBundle(api_key="synthetic-test-key")
        )
        assert (
            newer.source_id == first.source_id
            and newer.source_revision_id != first.source_revision_id
        )
        assert (
            diagnostics.list_deferred_pages(first.source_id)[0].unit_revision_id
            == newer.units[0].target_revision_id
        )
        calls.clear()
        with pytest.raises(RetryTargetChanged, match="资料版本"):
            retry_source(
                kb_dir,
                first.source_id,
                deferred_page_paths=selected.page_paths,
                source_revision_id=selected.source_revision_id,
                deferred_unit_revisions=selected.deferred_unit_revisions,
            )
        with pytest.raises(RetryTargetChanged, match="处理版本"):
            retry_source(
                kb_dir,
                first.source_id,
                deferred_page_paths=selected.page_paths,
                source_revision_id=newer.source_revision_id,
                unit_revision_id=first.units[0].target_revision_id,
            )
        assert calls == []


@pytest.mark.integration
def test_workbook_publication_preserves_other_units_deferred_pages(kb_dir, tmp_path, monkeypatch):
    from openpyxl import Workbook

    from ultrakb.agent import compiler
    from ultrakb.application.documents import import_document
    from ultrakb.application.views import published_scope
    from ultrakb.config import LlmCredentialBundle
    from ultrakb.storage.knowledge_store import KnowledgeStore

    workbook = Workbook()
    workbook.active.title = "Alpha"
    workbook.active.append(["First sheet text"])
    workbook.create_sheet("Beta").append(["Second sheet text"])
    path = tmp_path / "workbook.xlsx"
    workbook.save(path)

    async def compile_sheet(doc_name, source, *args, **kwargs):
        if "First sheet text" in source.read_text(encoding="utf-8"):
            report_deferred_page("concepts/alpha.md", reason="Synthetic worksheet failure")

    publish = KnowledgeStore.publish

    def inspect_publish(store, prepared, *args, **kwargs):
        outcome = store.compilation_outcome(prepared.revision_id)
        if outcome.deferred_pages:
            assert DiagnosticsStore(store.root, store.identity).list_deferred_pages() == ()
        return publish(store, prepared, *args, **kwargs)

    monkeypatch.setattr(compiler, "compile_short_doc", compile_sheet)
    monkeypatch.setattr(KnowledgeStore, "publish", inspect_publish)
    result = import_document(kb_dir, path, bundle=LlmCredentialBundle(api_key="synthetic-test-key"))
    assert result.status == "added" and len(result.units) == 2, result
    identity = published_scope(kb_dir).knowledge.identity
    pending = DiagnosticsStore(kb_dir, identity).list_deferred_pages(result.source_id)
    assert [(row.page_path, row.unit_id) for row in pending] == [
        ("concepts/alpha.md", result.units[0].unit_id),
    ]


@pytest.mark.integration
@pytest.mark.parametrize("predecessor", (41, 42, None))
def test_shared_workbook_page_can_be_retried_after_a_peer_publishes(
    kb_dir,
    tmp_path,
    monkeypatch,
    predecessor,
):
    from contextvars import ContextVar

    from openpyxl import Workbook
    from test_storage_v40_to_v41 import _downgrade

    from ultrakb.agent import compiler
    from ultrakb.application.diagnostics import plan_source_page_retry
    from ultrakb.application.documents import import_document
    from ultrakb.application.knowledge_bases import open_workspace
    from ultrakb.application.source_retry import retry_source
    from ultrakb.application.views import published_scope
    from ultrakb.config import LlmCredentialBundle

    workbook = Workbook()
    workbook.active.title = "Alpha"
    workbook.active.append(["First sheet fact"])
    workbook.create_sheet("Beta").append(["Second sheet fact"])
    filename = tmp_path / "shared.xlsx"
    workbook.save(filename)
    page = "concepts/shared.md"
    failing = True
    compiling_alpha = ContextVar("compiling_alpha", default=False)
    actions = []

    first_fact = "Second sheet fact." if predecessor is None else "First sheet fact."

    class Creation:
        missing = 1

        async def generate(self):
            if failing and (predecessor is not None or compiling_alpha.get()):
                raise ValueError("Synthetic failure while generating the shared page")
            actions.append("create")
            return {"description": "Shared", "content": first_fact}

    async def update(**options):
        actions.append("update")
        assert first_fact in options["page_path"].read_text(encoding="utf-8")
        return {"description": "Shared", "content": "First sheet fact. Second sheet fact."}

    async def compile_sheet(doc_name, path, root, model, *, max_concurrency, bundle, scope):
        original = path.read_text(encoding="utf-8")
        token = compiling_alpha.set("First sheet fact" in original)
        try:
            await compiler._compile_concepts(
                scope.wiki_dir,
                root,
                model,
                {"role": "system", "content": "Use the original sheet."},
                {"role": "user", "content": original},
                "Retained worksheet summary.",
                doc_name,
                max_concurrency,
                rewrite_summary=True,
                bundle=bundle,
            )
        finally:
            compiling_alpha.reset(token)

    monkeypatch.setattr(
        compiler,
        "_llm_call",
        lambda *args, **kwargs: json.dumps(
            {"concepts": {"create": [{"name": "shared"}]}, "entities": {}}
        ),
    )
    monkeypatch.setattr(compiler, "compile_short_doc", compile_sheet)
    monkeypatch.setattr(
        "ultrakb.agent.create_generation.prepare_page_creation",
        lambda **_: Creation(),
    )
    monkeypatch.setattr("ultrakb.agent.update_generation.generate_page_update", update)

    imported = import_document(
        kb_dir, filename, bundle=LlmCredentialBundle(api_key="synthetic-test-key")
    )
    assert imported.status == "added", imported
    source = imported.source_id
    identity = published_scope(kb_dir).knowledge.identity
    diagnostics = DiagnosticsStore(kb_dir, identity)
    by_name = {unit.name: unit.target_revision_id for unit in imported.units}
    pending = diagnostics.list_deferred_pages(source)
    assert {row.unit_label for row in pending} == (
        {"Alpha"} if predecessor is None else {"Alpha", "Beta"}
    )
    assert all(row.page_path == page for row in pending)
    assert set(plan_source_page_retry(kb_dir, source).deferred_unit_revisions) == {
        (page, row.unit_revision_id) for row in pending
    }

    # Reproduce the old ledger's overwrite while retaining both publication receipts.
    if predecessor is not None:
        with open_database(kb_dir) as db, db.transaction() as connection:
            connection.execute(
                "DELETE FROM ukb_deferred_pages WHERE unit_revision_id = ?", (by_name["Alpha"],)
            )
        _downgrade(kb_dir, predecessor)
        assert open_workspace(kb_dir) == predecessor
        assert {row.unit_revision_id for row in diagnostics.list_deferred_pages(source)} == {
            by_name["Alpha"],
            by_name["Beta"],
        }

    failing = False
    for name in ["Alpha"] if predecessor is None else ["Alpha", "Beta"]:
        revision = by_name[name]
        target = plan_source_page_retry(
            kb_dir,
            source,
            page_paths=[page],
            unit_revision_id=revision,
        )
        assert target.deferred_unit_revisions == ((page, revision),)
        result = retry_source(
            kb_dir,
            source,
            source_revision_id=target.source_revision_id,
            deferred_page_paths=target.page_paths,
            deferred_unit_revisions=target.deferred_unit_revisions,
        )
        assert result.status in {"partial", "added"}, result
    assert actions == ["create", "update"]
    assert not diagnostics.list_deferred_pages(source)
    published = published_scope(kb_dir).knowledge
    assert b"First sheet fact. Second sheet fact." in published.read(page)
    assert set(published.page_input_revisions()[page]) == set(by_name.values())


@pytest.mark.integration
def test_deferred_batch_ignores_a_retired_worksheet_even_with_an_old_pending_record(
    kb_dir, tmp_path, monkeypatch
):
    from openpyxl import Workbook

    from ultrakb.agent import compiler, deferred_compilation
    from ultrakb.application.diagnostics import plan_source_page_retry, read_source_diagnostics
    from ultrakb.application.documents import import_document
    from ultrakb.application.source_retry import retry_source
    from ultrakb.application.views import published_scope
    from ultrakb.config import LlmCredentialBundle

    file = tmp_path / "changed.xlsx"
    book = Workbook()
    book.active.title = "Alpha"
    book.active["A1"] = "First fact"
    book.create_sheet("Beta")["A1"] = "Second fact"
    book.save(file)
    alpha_page, beta_page = "concepts/alpha.md", "concepts/beta.md"

    async def defer_sheet(doc_name, source, *args, **kwargs):
        page = alpha_page if "First fact" in source.read_text(encoding="utf-8") else beta_page
        report_deferred_page(page, reason="Synthetic worksheet failure")

    async def finish_page(*, wiki, target, paths, **kwargs):
        assert target.unit_id == units["Beta"].unit_id and paths == (beta_page,)
        page = wiki / beta_page
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text("# Beta\n\nRecovered worksheet fact.", encoding="utf-8")

    monkeypatch.setattr(compiler, "compile_short_doc", defer_sheet)
    monkeypatch.setattr(deferred_compilation, "compile_deferred_document", finish_page)
    bundle = LlmCredentialBundle(api_key="synthetic-test-key")
    first = import_document(kb_dir, file, bundle=bundle)
    assert first.status == "added", first
    units = {unit.name: unit for unit in first.units}
    book.remove(book["Alpha"])
    book["Beta"]["A1"] = "Updated second fact"
    book.save(file)
    updated = import_document(kb_dir, file, bundle=bundle)
    assert updated.status == "added", updated
    diagnostics = DiagnosticsStore(kb_dir, published_scope(kb_dir).knowledge.identity)
    old_rows = diagnostics.list_deferred_pages(first.source_id, status="dismissed")
    assert [(row.page_path, row.unit_id) for row in old_rows] == [
        (alpha_page, units["Alpha"].unit_id)
    ]
    # Databases written before retirement dismissed the ledger may retain this row.
    diagnostics.record_deferred_page(
        first.source_id,
        alpha_page,
        unit_id=units["Alpha"].unit_id,
        unit_revision_id=units["Alpha"].target_revision_id,
    )
    plan = plan_source_page_retry(kb_dir, first.source_id)
    assert plan.page_paths == (beta_page,)
    assert read_source_diagnostics(kb_dir, first.source_id)["counts"]["deferred_pending"] == 1
    with pytest.raises(ValueError, match="处理版本已变化"):
        plan_source_page_retry(
            kb_dir,
            first.source_id,
            page_paths=[alpha_page],
            unit_revision_id=units["Alpha"].target_revision_id,
        )
    result = retry_source(
        kb_dir,
        first.source_id,
        source_revision_id=plan.source_revision_id,
        deferred_page_paths=plan.page_paths,
        deferred_unit_revisions=plan.deferred_unit_revisions,
    )
    assert result.status == "added", (result.message, result.units, result.quality)
    assert b"Recovered worksheet fact" in published_scope(kb_dir).knowledge.read(beta_page)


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
