"""Run the existing compiler against retained inputs and an immutable publication."""

import asyncio
import logging
import time
from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import replace
from typing import Any

from ultrakb.compilation_report import CompilationIncomplete, compilation_attempt
from ultrakb.context.workers import run_blocking
from ultrakb.knowledge_scope import KnowledgeScope
from ultrakb.llm_usage import usage_context
from ultrakb.locks import LockCancelled
from ultrakb.mutation import RecoveryRequired
from ultrakb.storage.catalog_store import CatalogConflict, CatalogStore
from ultrakb.storage.checkpoint_store import CompileCheckpointStore
from ultrakb.storage.compile_binding import compile_binding
from ultrakb.storage.compile_inputs import materialize_inputs, prepare_compiled_revision
from ultrakb.storage.compile_workspace import materialize_baseline
from ultrakb.storage.deferred_retry_intents import DeferredRetryScope
from ultrakb.storage.diagnostics_store import DiagnosticsStore
from ultrakb.storage.knowledge_store import KnowledgeStore, PublicationConflict
from ultrakb.storage.pending_store import PendingStore
from ultrakb.storage.wiki_projection import ProjectionConflict
from ultrakb.validation_policy import (
    DEFAULT_VALIDATION_MODE,
    DiagnosticItem,
    PipelineStage,
    ValidationMode,
    ValidationPolicy,
    ValidationSeverity,
    parse_validation_mode,
)

from .connection_failures import operation_error_message
from .publications import sync_publication
from .recompilation import RecompileResult
from .task_stages import task_stage

logger = logging.getLogger(__name__)


def _resolve_snapshot_policy(config: Mapping[str, Any]) -> ValidationPolicy:
    mode = parse_validation_mode(config.get("validation_mode"), default=DEFAULT_VALIDATION_MODE)
    base = ValidationPolicy.for_mode(mode)
    overrides = config.get("validation_policy")
    if not isinstance(overrides, Mapping):
        return base
    return ValidationPolicy(
        mode=base.mode,
        allow_partial_publish=bool(
            overrides.get("allow_partial_publish", base.allow_partial_publish)
        ),
        enable_llm_link_disambiguation=bool(
            overrides.get("enable_llm_link_disambiguation", base.enable_llm_link_disambiguation)
        ),
        conservative_context_window=int(
            overrides.get("conservative_context_window", base.conservative_context_window)
        ),
        input_changed_retries=int(
            overrides.get("input_changed_retries", base.input_changed_retries)
        ),
    )


def _import_root(scope, context, source_revision_id):
    from ultrakb.llm_usage import active_scope

    usage = active_scope()
    from ultrakb.storage.discovery_store import DiscoveryStore

    return (
        (usage.root_import_id if usage else None)
        or DiscoveryStore(scope.kb_dir, scope.knowledge.identity).import_root(source_revision_id)
        or context.storage_execution.model_budget_id
    )


async def recompile_stored(
    scope,
    source_id,
    *,
    unit_id,
    context,
    version,
    model,
    max_concurrency,
    deferred_page_paths=(),
    expected_unit_revision=None,
    claimed_work=None,
):
    base = scope.knowledge
    from .storage_recompilation import confirmation_version, confirmed_result, target_fingerprint

    targets = target_fingerprint(scope) if version is not None else None
    if version is not None and version != confirmation_version(scope, targets=targets):
        return RecompileResult("conflict", message="Knowledge changed after confirmation")
    if unit_id is None:
        return RecompileResult("blocked", message="Select an explicit retained processing unit")
    source = CatalogStore(scope.kb_dir, base.identity).source(source_id)
    if source.removed or source.contribution_empty:
        return RecompileResult(
            "blocked", message="The source contribution is excluded; historical evidence retained"
        )
    target = CatalogStore(scope.kb_dir, base.identity).unit(unit_id)
    if target.source_id != source_id:
        raise ValueError("The compilation unit belongs to another source")
    if expected_unit_revision is not None and (
        target.unit_revision_id != expected_unit_revision
        or expected_unit_revision not in base.unit_revisions()
    ):
        return RecompileResult("conflict", message="待补页对应的处理版本已变化。")
    if version is not None and targets != target_fingerprint(scope):
        return RecompileResult("conflict", message="Retained inputs changed after confirmation")
    processing = CatalogStore(scope.kb_dir, base.identity).processing(target.processing_id)
    from ultrakb.storage.coordination import storage_stage
    from ultrakb.storage.recognition_binding import require_gate

    with storage_stage(scope.kb_dir, base.identity, read_only=True) as db:
        try:
            require_gate(db, target.processing_id)
        except CatalogConflict:
            return RecompileResult(
                "blocked",
                target.doc_name,
                message="Necessary PDF body is incomplete; explicitly continue recognition first",
            )
    if processing.content_state != "content":
        return RecompileResult(
            "blocked",
            target.doc_name,
            message="Original retained; no reliable content to compile "
            f"({processing.content_state})",
        )
    active = set(base.unit_revisions())
    previous = next(
        (
            unit
            for unit in sorted(
                base.input_units(), key=lambda unit: unit.unit_revision_id not in active
            )
            if unit.unit_id == target.unit_id
        ),
        None,
    )
    previous = (
        (
            previous,
            CatalogStore(scope.kb_dir, base.identity).processing(previous.processing_id).decision,
        )
        if previous
        else None
    )
    if context.storage_identity not in (None, base.identity):
        raise ValueError("The compilation context belongs to another database generation")
    context.storage_identity = base.identity
    started, result, execution_began = time.monotonic(), None, False

    def worker(bundle):
        async def compile_owned():
            nonlocal result
            result = await _compile(
                scope,
                target,
                context,
                bundle,
                model,
                max_concurrency,
                deferred_page_paths=deferred_page_paths,
                claimed_work=claimed_work,
            )

        asyncio.run(compile_owned())

    try:
        with context.begin(scope.kb_dir) as bundle:
            execution_began = True
            with usage_context(
                source_id=target.source_id,
                source_revision_id=target.source_revision_id,
                unit_id=target.unit_id,
                unit_revision_id=target.unit_revision_id,
                root_import_id=_import_root(scope, context, target.source_revision_id),
            ):
                await run_blocking(lambda: worker(bundle))
    except (asyncio.CancelledError, Exception) as error:
        if result is not None:
            result = replace(result, unfinished=(*result.unfinished, "confirm execution cleanup"))
        else:
            result = RecompileResult(
                "stopped"
                if isinstance(error, (LockCancelled, asyncio.CancelledError))
                else "blocked",
                target.doc_name,
                message=operation_error_message(error),
                error_type=type(error).__name__,
                unfinished=("compilation",),
            )
    result = _result_receipt(
        scope,
        target,
        processing.decision,
        previous,
        result,
        context if execution_began else None,
        started,
    )
    return confirmed_result(scope, result, targets, confirmed=version is not None)


def _result_receipt(scope, target, decision, previous, result, context, started):
    from ultrakb.ingest_result import ImportUnitOutcome

    from .result_usage import confirm_result_usage

    compiled = result.status == "compiled"
    actual, actual_decision = (target, decision) if compiled else previous or (None, None)
    unit = ImportUnitOutcome(
        target.unit_id,
        "completed" if compiled else result.status,
        target.unit_revision_id,
        successful_revision_id=actual.unit_revision_id if actual else None,
        successful_source_revision_id=actual.source_revision_id if actual else None,
        knowledge_revision_id=result.knowledge_revision_id
        if compiled
        else (scope.knowledge.publication.revision_id if actual else None),
        view_id=scope.view_id,
        key=target.key,
        name=target.doc_name,
        doc_name=target.doc_name,
        length_class=decision.length_class,
        execution_mode=decision.execution_mode,
        processing=actual_decision.model_dump(mode="json") if actual_decision else None,
        target_processing=decision.model_dump(mode="json"),
        error_type=result.error_type,
        quality=result.quality,
        message=result.message,
        unfinished=result.unfinished,
        proposal_id=result.proposal_id,
    )
    unit = confirm_result_usage(
        unit,
        context,
        scope.kb_dir,
        scope.knowledge.identity,
        source_id=target.source_id,
        unit_id=target.unit_id,
    )
    result = replace(
        result,
        units=(unit,),
        kind=decision.length_class,
        execution_mode=decision.execution_mode,
        elapsed=time.monotonic() - started,
        unfinished=tuple(dict.fromkeys((*result.unfinished, *unit.unfinished))),
    )
    return confirm_result_usage(
        result,
        context,
        scope.kb_dir,
        scope.knowledge.identity,
        source_id=target.source_id,
    )


async def _compile(
    scope,
    target,
    context,
    bundle,
    model,
    max_concurrency,
    *,
    deferred_page_paths=(),
    claimed_work=None,
):
    from ultrakb.agent.compiler import compile_long_doc, compile_short_doc
    from ultrakb.storage.index_store import IndexStore

    base = scope.knowledge
    execution = context.storage_execution
    config = context.snapshot.values()["effective"]
    validation_policy = _resolve_snapshot_policy(config)
    validation_mode = validation_policy.mode
    store = KnowledgeStore(base.root, base.identity)
    pending = PendingStore(base.root, base.identity)
    retry = (
        DeferredRetryScope(view_id=scope.view_id, page_paths=tuple(sorted(deferred_page_paths)))
        if deferred_page_paths
        else None
    )
    work = claimed_work or pending.enqueue(
        target.source_revision_id,
        unit_revision_id=target.unit_revision_id,
        root_import_id=(
            execution.model_budget_id
            if retry is not None
            else _import_root(scope, context, target.source_revision_id)
        ),
        deferred_retry=retry,
    )
    if work.status in {"failed", "blocked", "interrupted", "stopped"}:
        work = pending.retry(work.intent_id)
    if work.status == "pending":
        work = pending.start(pending.claim(intent_id=work.intent_id))
    if work is None or work.status not in {"started", "completed"}:
        raise RecoveryRequired("The compilation claim is no longer available")
    from ultrakb.storage.import_candidates import ImportCandidates

    candidates = ImportCandidates(base.root, base.identity)
    prepared, accepted, report, checkpoints = None, None, None, None
    try:
        if work.status == "started":
            pending.bind_execution(work, execution)
            if retry is not None:
                deferred_page_paths = pending.deferred_paths(work, retry)
                if not deferred_page_paths:
                    if not pending.finish(work, status="completed", deferred_already_resolved=True):
                        raise RecoveryRequired("The deferred retry claim is no longer available")
                    context._storage_result = "completed"
                    return RecompileResult("skipped", target.doc_name, message="所选页面已补全。")
        prepared = store.committed_import(work, view_id=scope.view_id)
        candidate = candidates.find(work, scope.view_id) if prepared is None else None
        if (
            candidate is not None
            and candidate["status"] in {"ready", "awaiting_confirmation"}
            and not candidate["sync_ready"]
        ):
            candidate = candidates.reprepare_sync(candidate, execution)
        if candidate is not None:
            prepared = candidate["prepared"]
        if prepared is None:
            current = store.bind(view_id=scope.view_id)
            if current.publication_id != base.publication_id:
                raise PublicationConflict(
                    "Knowledge changed before compilation; review the current publication"
                )
            processing = CatalogStore(base.root, base.identity).processing(target.processing_id)
            indexes = IndexStore(base.root, base.identity)
            index = next(
                (
                    item
                    for item in base.index_revisions()
                    if indexes.revision(item).unit_revision_id == target.unit_revision_id
                ),
                None,
            )
            segmented = processing.decision.execution_mode == "segmented"
            if deferred_page_paths and segmented and index is None:
                raise CatalogConflict("待补页缺少原发布版本的索引，请检查资料。")
            object_id = {
                "unit_revision_id": target.unit_revision_id,
                "view_id": scope.view_id,
                "publication_id": base.publication_id,
            }
            if deferred_page_paths:
                object_id["deferred_page_paths"] = list(deferred_page_paths)
            checkpoints = CompileCheckpointStore(base.root, base.identity).for_work(
                execution.model_budget_id,
                object_id=object_id,
                conditions={"fingerprint": context.executor.fingerprint, "compiler": 3},
                execution_id=execution.execution_id,
                attempt_id=work.attempt_id,
                policy=validation_mode,
            )
            from ultrakb.storage.compile_summary_recovery import authorize_summary_recovery

            authorize_summary_recovery(checkpoints)
            with ExitStack() as temporary:
                with task_stage(
                    context,
                    "compile.inputs.v1",
                    source_revision_id=target.source_revision_id,
                    unit_revision_id=target.unit_revision_id,
                ):
                    baseline = temporary.enter_context(materialize_baseline(base, ()))
                    inputs = materialize_inputs(base, baseline, target)
                if segmented and index is None:
                    from .storage_indexing import prepare_document_index

                    with context.activity("indexing"):
                        index = prepare_document_index(
                            base, target, processing, baseline, context, bundle, model
                        )
                private = KnowledgeScope(
                    kb_dir=base.root,
                    view_id=scope.view_id,
                    wiki_dir=baseline.directory,
                    private_workspace=baseline.private,
                )
                with (
                    task_stage(
                        context,
                        "compile.generate.v1",
                        source_revision_id=target.source_revision_id,
                        unit_revision_id=target.unit_revision_id,
                    ),
                    compile_binding(
                        checkpoints, view_id=scope.view_id, document=target.doc_name, inputs=inputs
                    ),
                    compilation_attempt(policy=validation_policy) as report,
                ):
                    options = {
                        "max_concurrency": max_concurrency or config.get("compile_concurrency", 4),
                        "bundle": bundle,
                        "scope": private,
                    }
                    if deferred_page_paths:
                        from ultrakb.agent.deferred_compilation import compile_deferred_document
                        from ultrakb.storage.deferred_compile_inputs import retained_deferred_plans

                        await compile_deferred_document(
                            base=base,
                            target=target,
                            wiki=baseline.directory,
                            config=config,
                            model=model or config["model"],
                            bundle=bundle,
                            max_concurrency=options["max_concurrency"],
                            navigation=indexes.document(index) if segmented else None,
                            paths=deferred_page_paths,
                            retained=retained_deferred_plans(
                                base, target.unit_revision_id, deferred_page_paths
                            ),
                        )
                    elif segmented:
                        document = indexes.document(index)
                        if document.get("navigation_status") == "coarse":
                            from ultrakb.compilation_report import report_compile_issue

                            report_compile_issue("navigation_coarse")
                        await compile_long_doc(
                            target.doc_name,
                            baseline.directory / f"summaries/{target.doc_name}.md",
                            document["doc_id"],
                            base.root,
                            model or config["model"],
                            navigation=document["structure"],
                            **options,
                        )
                    else:
                        await compile_short_doc(
                            target.doc_name,
                            baseline.directory / f"sources/{target.doc_name}.md",
                            base.root,
                            model or config["model"],
                            **options,
                        )
                with task_stage(
                    context, "compile.validate.v1", unit_revision_id=target.unit_revision_id
                ):
                    report.require_complete()
                    if deferred_page_paths and set(deferred_page_paths) <= set(
                        report.deferred_pages
                    ):
                        raise CompilationIncomplete(
                            tuple(report.quality),
                            tuple(deferred_page_paths),
                            "所选待补页均未完成。",
                        )
                    context.check_stop()
                with task_stage(
                    context, "compile.persist.v1", unit_revision_id=target.unit_revision_id
                ):
                    quality = list(report.quality)
                    remaining_pages = tuple(report.deferred_pages)
                    diag_store = DiagnosticsStore(base.root, base.identity)
                    if deferred_page_paths:
                        remaining_pages += tuple(
                            row.page_path
                            for row in diag_store.list_deferred_pages(
                                target.source_id, status="pending"
                            )
                            if row.unit_revision_id == target.unit_revision_id
                            and row.page_path not in deferred_page_paths
                        )
                    if remaining_pages and "partial_published" not in quality:
                        quality.append("partial_published")
                    compiled_outcome = checkpoints.record_outcome(
                        quality=quality,
                        unfinished=report.unfinished,
                        deferred_pages=remaining_pages,
                        retried_pages=deferred_page_paths,
                        diagnostics_count=len(report.diagnostics),
                    )
                    prepared = prepare_compiled_revision(
                        store,
                        base,
                        baseline,
                        target,
                        work,
                        index_revisions=(index,) if index else (),
                        compile_outcome=compiled_outcome,
                    )
                    candidate = candidates.retain(prepared, base, execution)
                    try:
                        if report.diagnostics:
                            diag_store.record_diagnostics(
                                target.source_id,
                                report.diagnostics,
                                source_revision_id=target.source_revision_id,
                                unit_id=target.unit_id,
                                unit_revision_id=target.unit_revision_id,
                                execution_id=execution.execution_id,
                            )
                    except Exception:
                        logger.warning("Could not persist compilation diagnostics", exc_info=True)
        rebased_once = False
        if (
            candidate is not None
            and candidate["status"] != "accepted"
            and (candidate["conflicts"] or candidate["status"] == "superseded")
        ):
            baseline_advanced = (
                "knowledge_baseline_changed" in candidate["conflicts"]
                or candidate["status"] == "superseded"
            )
            if (
                not deferred_page_paths
                and validation_mode is ValidationMode.LENIENT
                and baseline_advanced
            ):
                rebase_result = candidates.rebase_or_split(
                    candidate,
                    execution,
                    allow_partial_publish=validation_policy.allow_partial_publish,
                )
                rebased_once = True
                if rebase_result["action"] == "rebased":
                    candidate = rebase_result["candidate"]
                    prepared = candidate["prepared"]
                    try:
                        DiagnosticsStore(base.root, base.identity).record_diagnostics(
                            target.source_id,
                            [
                                DiagnosticItem(
                                    code="import_rebased_on_head",
                                    severity=ValidationSeverity.AUTO_REPAIRED,
                                    stage=PipelineStage.PUBLISHING.value,
                                    message=(
                                        "基线并发推进且无人工冲突页，"
                                        "已在最新 head 自动执行增量 rebase 发布"
                                    ),
                                    repair_action="rebased_on_latest_head",
                                )
                            ],
                            source_revision_id=target.source_revision_id,
                            unit_id=target.unit_id,
                            unit_revision_id=target.unit_revision_id,
                            execution_id=execution.execution_id,
                        )
                    except Exception:
                        logger.warning("Could not persist rebase diagnostic", exc_info=True)
                elif rebase_result["action"] == "split":
                    candidate = rebase_result["candidate"]
                    published_pages = rebase_result["published_pages"]
                    if rebase_result.get("published_prepared") is not None:
                        try:
                            sync_publication(
                                base.root, base.identity, rebase_result["published_prepared"]
                            )
                        except Exception:
                            logger.warning(
                                "Could not sync non-conflicted published pages", exc_info=True
                            )
                    try:
                        DiagnosticsStore(base.root, base.identity).record_diagnostics(
                            target.source_id,
                            [
                                DiagnosticItem(
                                    code="import_partial_conflict_isolated",
                                    severity=ValidationSeverity.SOFT_WARNING,
                                    stage=PipelineStage.PUBLISHING.value,
                                    message=(
                                        f"已照常发布 {len(published_pages)} 个无冲突页，"
                                        f"仅 {len(rebase_result['conflicts'])} 个真正冲突页转入待审"
                                    ),
                                    repair_action="published_clean_pages_isolated_conflicts",
                                    recoverable=True,
                                )
                            ],
                            source_revision_id=target.source_revision_id,
                            unit_id=target.unit_id,
                            unit_revision_id=target.unit_revision_id,
                            execution_id=execution.execution_id,
                        )
                    except Exception:
                        logger.warning(
                            "Could not persist partial conflict diagnostic", exc_info=True
                        )
            if candidate["status"] != "accepted" and (
                candidate["conflicts"] or candidate["status"] == "superseded"
            ):
                context._storage_result = "completed"
                return RecompileResult(
                    "blocked",
                    target.doc_name,
                    proposal_id=candidate["proposal_id"],
                    message="Compiled changes retained; review before replacing human content",
                    unfinished=("import_review",),
                )
        with task_stage(context, "knowledge.publish.v1", unit_revision_id=target.unit_revision_id):
            try:
                publication = store.publish(
                    prepared,
                    check_cancelled=context.check_stop,
                    execution_id=execution.execution_id,
                )
            except PublicationConflict:
                publication = store.committed_publication(prepared)
                if (
                    publication is None
                    and not deferred_page_paths
                    and not rebased_once
                    and candidate is not None
                    and validation_mode is ValidationMode.LENIENT
                ):
                    retry_rebase = candidates.rebase_or_split(
                        candidate,
                        execution,
                        allow_partial_publish=validation_policy.allow_partial_publish,
                    )
                    if retry_rebase["action"] == "rebased":
                        candidate = retry_rebase["candidate"]
                        prepared = candidate["prepared"]
                        publication = store.publish(
                            prepared,
                            check_cancelled=context.check_stop,
                            execution_id=execution.execution_id,
                        )
                    elif retry_rebase["action"] == "split":
                        context._storage_result = "completed"
                        return RecompileResult(
                            "blocked",
                            target.doc_name,
                            proposal_id=retry_rebase["candidate"]["proposal_id"],
                            message=(
                                "Compiled changes retained; review before replacing human content"
                            ),
                            unfinished=("import_review",),
                        )
                if publication is None:
                    raise
            except Exception:
                publication = store.committed_publication(prepared)
                if publication is None:
                    raise
            accepted = RecompileResult(
                "compiled",
                target.doc_name,
                version=publication.publication_id,
                knowledge_revision_id=publication.revision_id,
                unfinished=("synchronize wiki",),
                quality_known=False,
            )
            context._storage_result = "completed"
        try:
            outcome = store.compilation_outcome(publication.revision_id)
            accepted = replace(
                accepted, quality=outcome.quality, quality_known=outcome.quality_known
            )
        except Exception:
            accepted = replace(
                accepted, unfinished=(*accepted.unfinished, "confirm compiler quality")
            )
        with task_stage(context, "wiki.sync.v1", unit_revision_id=target.unit_revision_id):
            projection = sync_publication(base.root, base.identity, prepared)
        return replace(
            accepted,
            unfinished=tuple(
                item
                for item in accepted.unfinished
                if item != "synchronize wiki" or projection.status != "synced"
            ),
        )
    except BaseException as error:
        if accepted is not None:
            context._storage_result = "completed"
            return replace(accepted, message="Published; file synchronization needs confirmation")
        context._storage_result = (
            "cancelled" if isinstance(error, (LockCancelled, asyncio.CancelledError)) else "failed"
        )
        if prepared is None or retry is not None:
            try:
                pending.finish(
                    work,
                    status="stopped" if context._storage_result == "cancelled" else "failed",
                    error_code=type(error).__name__,
                )
            except Exception:
                logger.warning("Could not confirm compilation failure", exc_info=True)
        if isinstance(error, (CatalogConflict, PublicationConflict, ProjectionConflict)):
            return RecompileResult(
                "conflict", target.doc_name, message=operation_error_message(error)
            )
        from ultrakb.agent.page_response import PageResponseError

        quality = list(report.quality) if report else []
        unfinished = list(report.unfinished) if report else []
        if isinstance(error, CompilationIncomplete):
            quality.extend(error.quality)
            unfinished.extend(error.unfinished)
        if isinstance(error, PageResponseError):
            quality.append(error.code)
        if not unfinished:
            unfinished.append("compilation")
        if checkpoints is not None:
            try:
                outcome = checkpoints.record_outcome(
                    quality=quality,
                    unfinished=unfinished,
                    quality_known=report is not None,
                    deferred_pages=tuple(report.deferred_pages) if report else (),
                    diagnostics_count=len(report.diagnostics) if report else 0,
                )
                quality, unfinished = list(outcome.quality), list(outcome.unfinished)
            except Exception:
                unfinished.append("confirm compiler quality")
        if report is not None and report.diagnostics:
            try:
                DiagnosticsStore(base.root, base.identity).record_diagnostics(
                    target.source_id,
                    report.diagnostics,
                    source_revision_id=target.source_revision_id,
                    unit_id=target.unit_id,
                    unit_revision_id=target.unit_revision_id,
                    execution_id=execution.execution_id,
                )
            except Exception:
                logger.warning("Could not persist failed compilation diagnostics", exc_info=True)
        return RecompileResult(
            "stopped"
            if context._storage_result == "cancelled"
            else "failed"
            if isinstance(error, CompilationIncomplete)
            or isinstance(error, PageResponseError)
            and error.code == "compile_repair_exhausted"
            else "blocked",
            target.doc_name,
            message=operation_error_message(error),
            error_type=type(error).__name__,
            quality=tuple(dict.fromkeys(quality)),
            quality_known=report is not None and "confirm compiler quality" not in unfinished,
            unfinished=tuple(dict.fromkeys(unfinished)),
        )
