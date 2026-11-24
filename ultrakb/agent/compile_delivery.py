"""Publish validated compilation results and navigation without invoking a model."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from ultrakb import frontmatter
from ultrakb.agent.compile_plan import CompilePlan
from ultrakb.agent.page_updates import UnchangedPage
from ultrakb.compilation_report import (
    active_allow_partial_publish,
    active_validation_mode,
    report_deferred_page,
    report_diagnostic,
)
from ultrakb.locks import atomic_write_text
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    ValidationMode,
    ValidationPolicy,
    ValidationSeverity,
    parse_validation_mode,
)


def publish_compile_results(
    wiki_dir: Path,
    doc_name: str,
    plan: CompilePlan,
    *,
    summary: str,
    concept_results: Sequence[tuple[str, str | UnchangedPage, bool, str] | BaseException] = (),
    entity_results: Sequence[tuple[str, str | UnchangedPage, str, str] | BaseException] = (),
    doc_brief: str = "",
    doc_type: str = "short",
    rewrite_summary: bool = False,
    original_path: str | None = None,
    policy: ValidationPolicy | ValidationMode | str | None = None,
    allow_partial_publish: bool | None = None,
) -> None:
    """Commit generated pages or retain their prior versions after delivery failures."""
    import sys

    from ultrakb.agent.compiler import (
        _backlink_concepts,
        _backlink_entities,
        _backlink_summary,
        _backlink_summary_entities,
        _sanitize_concept_name,
        _update_index,
        _write_concept,
        _write_entity,
        _write_summary,
        check_model_stop,
        list_existing_wiki_targets,
        logger,
        raise_if_terminal,
        report_compile_issue,
        strip_ghost_wikilinks,
    )

    if isinstance(policy, ValidationPolicy):
        mode = policy.mode
        partial_allowed = (
            policy.allow_partial_publish if allow_partial_publish is None else allow_partial_publish
        )
    elif policy is not None:
        mode = parse_validation_mode(policy)
        partial_allowed = (
            ValidationPolicy.for_mode(mode).allow_partial_publish
            if allow_partial_publish is None
            else allow_partial_publish
        )
    else:
        mode = active_validation_mode(ValidationMode.LENIENT)
        partial_allowed = (
            active_allow_partial_publish(default=(mode is ValidationMode.LENIENT))
            if allow_partial_publish is None
            else allow_partial_publish
        )
    check_model_stop()
    # Validate proposed aliases before page/summary writes. In lenient mode, bad
    # alias metadata on one page is isolated rather than aborting the whole document.
    plan_aliases: dict[tuple[str, str], list[str]] = {}
    for kind in ("concepts", "entities"):
        group = getattr(plan, kind)
        for item in [*group.create, *group.update]:
            if "aliases" not in item:
                continue
            name = _sanitize_concept_name(item["name"])
            try:
                aliases = frontmatter.alias_values(item["aliases"])
                path = wiki_dir / kind / f"{name}.md"
                if path.is_file():
                    frontmatter.merge_aliases(path.read_bytes().decode("utf-8"), aliases)
                plan_aliases[(kind, name)] = aliases
            except Exception as error:
                raise_if_terminal(error)
                if mode is ValidationMode.STRICT:
                    raise
                report_diagnostic(
                    DiagnosticItem(
                        code="page_aliases_skipped",
                        severity=ValidationSeverity.SOFT_WARNING,
                        stage=PipelineStage.PUBLISHING.value,
                        message=f"页面 {kind}/{name}.md 的别名合并校验失败，已跳过别名更新",
                        target_path=f"{kind}/{name}.md",
                        repair_action="skipped_invalid_aliases",
                    )
                )
    accepted_aliases: set[tuple[str, str]] = set()
    source_file = f"summaries/{doc_name}.md"
    related_items = plan.concepts.related
    entity_related = plan.entities.related
    planned_concept_order = [
        _sanitize_concept_name(c["name"]) for c in plan.concepts.create + plan.concepts.update
    ]
    planned_entity_order = [
        _sanitize_concept_name(e["name"]) for e in plan.entities.create + plan.entities.update
    ]
    results, entity_results_list = list(concept_results), list(entity_results)
    total, etotal = len(results), len(entity_results_list)
    concept_names: list[str] = []
    concept_briefs_map: dict[str, str] = {}
    pending_writes: list[tuple[str, str, bool, str]] = []
    succeeded_concept_slugs: set[str] = set()
    entity_names: list[str] = []
    entity_meta: dict[str, tuple[str, str]] = {}
    entity_pending: list[tuple[str, str, str, str]] = []
    succeeded_entity_slugs: set[str] = set()

    if results:
        failure_types: list[str] = []
        failed_indices: list[tuple[int, str]] = []
        unchanged = 0
        for idx, concept_result in enumerate(results):
            if isinstance(concept_result, BaseException):
                raise_if_terminal(concept_result)
                if not isinstance(concept_result, Exception):
                    raise concept_result
            if isinstance(concept_result, Exception):
                logger.warning("Concept generation failed: %s", concept_result)
                failure_types.append(type(concept_result).__name__)
                failed_indices.append((idx, type(concept_result).__name__))
                continue
            name, page_content, is_update, brief = concept_result
            safe_name = _sanitize_concept_name(name)
            accepted_aliases.add(("concepts", safe_name))
            succeeded_concept_slugs.add(safe_name)
            if isinstance(page_content, UnchangedPage):
                unchanged += 1
                report_compile_issue("page_update_unchanged")
                logger.info("Concept %s unchanged: %s", name, page_content.reason)
                continue
            pending_writes.append((name, page_content, is_update, brief))
            concept_names.append(safe_name)
            if brief:
                concept_briefs_map[safe_name] = brief

        written = len(pending_writes)
        logger.info(
            "Concept results: %d written, %d unchanged, %d planned", written, unchanged, total
        )
        if written + unchanged < total:
            reason = ", ".join(sorted(set(failure_types))) if failure_types else "see log (stderr)"
            if not partial_allowed:
                report_compile_issue("concept_generation_incomplete", "concepts")
            else:
                report_compile_issue("concept_generation_incomplete")
                missing_slugs = [
                    slug for slug in planned_concept_order if slug not in succeeded_concept_slugs
                ]
                deferred_targets: list[str] = [f"concepts/{slug}.md" for slug in missing_slugs]
                if not deferred_targets:
                    deferred_targets = [f"concepts/deferred-{idx}.md" for idx, _ in failed_indices]
                for page_path in deferred_targets:
                    report_deferred_page(
                        page_path,
                        reason=f"概念页 {page_path} 生成失败（{reason}），已登记待补不阻断发布",
                        code="page_deferred",
                        stage=PipelineStage.COMPILING_PAGES.value,
                    )
            sys.stdout.write(
                f"    [WARN] {total} concept(s) planned but only {written} written "
                f"for {doc_name} ({reason}).\n"
            )
            sys.stdout.flush()

    if entity_results_list:
        entity_failure_types: list[str] = []
        entity_failed_indices: list[tuple[int, str]] = []
        unchanged = 0
        for idx, entity_result in enumerate(entity_results_list):
            if isinstance(entity_result, BaseException):
                raise_if_terminal(entity_result)
                if not isinstance(entity_result, Exception):
                    raise entity_result
            if isinstance(entity_result, Exception):
                logger.warning("Entity generation failed: %s", entity_result)
                entity_failure_types.append(type(entity_result).__name__)
                entity_failed_indices.append((idx, type(entity_result).__name__))
                continue
            name, page_content, brief, etype = entity_result
            safe_name = _sanitize_concept_name(name)
            accepted_aliases.add(("entities", safe_name))
            succeeded_entity_slugs.add(safe_name)
            if isinstance(page_content, UnchangedPage):
                unchanged += 1
                report_compile_issue("page_update_unchanged")
                logger.info("Entity %s unchanged: %s", name, page_content.reason)
                continue
            entity_pending.append((name, page_content, brief, etype))

        ewritten = len(entity_pending)
        logger.info(
            "Entity results: %d written, %d unchanged, %d planned", ewritten, unchanged, etotal
        )
        if ewritten + unchanged < etotal:
            reason = (
                ", ".join(sorted(set(entity_failure_types)))
                if entity_failure_types
                else "see log (stderr)"
            )
            if not partial_allowed:
                report_compile_issue("entity_generation_incomplete", "entities")
            else:
                report_compile_issue("entity_generation_incomplete")
                missing_entities = [
                    slug for slug in planned_entity_order if slug not in succeeded_entity_slugs
                ]
                deferred_entities: list[str] = [f"entities/{slug}.md" for slug in missing_entities]
                if not deferred_entities:
                    deferred_entities = [
                        f"entities/deferred-{idx}.md" for idx, _ in entity_failed_indices
                    ]
                for page_path in deferred_entities:
                    report_deferred_page(
                        page_path,
                        reason=f"实体页 {page_path} 生成失败（{reason}），已登记待补不阻断发布",
                        code="page_deferred",
                        stage=PipelineStage.COMPILING_PAGES.value,
                    )
            sys.stdout.write(
                f"    [WARN] {etotal} entity(ies) planned but only {ewritten} written "
                f"for {doc_name} ({reason}).\n"
            )
            sys.stdout.flush()

    planned_slugs = (
        succeeded_concept_slugs if (partial_allowed and results) else set(planned_concept_order)
    ) | {_sanitize_concept_name(s) for s in related_items}
    entity_planned = (
        succeeded_entity_slugs
        if (partial_allowed and entity_results_list)
        else set(planned_entity_order)
    ) | {_sanitize_concept_name(s) for s in entity_related}
    known_targets = (
        list_existing_wiki_targets(wiki_dir)
        | {f"concepts/{s}" for s in planned_slugs}
        | {f"entities/{s}" for s in entity_planned}
        | {f"summaries/{doc_name}"}
    )

    # Strip ghost wikilinks from entity bodies and write each page.
    for name, page_content, brief, etype in entity_pending:
        safe = _sanitize_concept_name(name)
        is_update = (wiki_dir / "entities" / f"{safe}.md").exists()
        cleaned, ghosts = (
            (page_content, []) if is_update else strip_ghost_wikilinks(page_content, known_targets)
        )
        if ghosts:
            logger.info(
                "stripped %d ghost wikilink(s) from entity %s: %s",
                len(ghosts),
                name,
                ghosts[:5],
            )
            if mode is ValidationMode.LENIENT:
                report_diagnostic(
                    DiagnosticItem(
                        code="ghost_wikilinks_stripped",
                        severity=ValidationSeverity.AUTO_REPAIRED,
                        stage=PipelineStage.PUBLISHING.value,
                        message=f"自动剥离实体页 entities/{safe}.md 中的 {len(ghosts)} 个无效双链",
                        target_path=f"entities/{safe}.md",
                        repair_action="stripped_brackets",
                    )
                )
        try:
            _write_entity(
                wiki_dir,
                name,
                cleaned,
                source_file,
                is_update,
                brief=brief,
                type_=etype,
                preserve_body=is_update,
            )
            entity_names.append(safe)
            entity_meta[safe] = (etype, brief)
        except Exception as error:
            raise_if_terminal(error)
            if not partial_allowed:
                raise
            logger.warning("Writing entity page entities/%s.md failed: %s", safe, error)
            report_compile_issue("entity_generation_incomplete")
            report_deferred_page(
                f"entities/{safe}.md",
                reason=f"写入实体页 entities/{safe}.md 失败（{type(error).__name__}），已登记待补",
                code="page_deferred",
                stage=PipelineStage.PUBLISHING.value,
            )

    # Strip unresolved wikilinks from concept bodies before writing.
    for i, (name, page_content, is_update, brief) in enumerate(pending_writes):
        safe = _sanitize_concept_name(name)
        cleaned, ghosts = (
            (page_content, []) if is_update else strip_ghost_wikilinks(page_content, known_targets)
        )
        if ghosts:
            logger.info(
                "stripped %d ghost wikilink(s) from concept %s: %s",
                len(ghosts),
                name,
                ghosts[:5],
            )
            if mode is ValidationMode.LENIENT:
                report_diagnostic(
                    DiagnosticItem(
                        code="ghost_wikilinks_stripped",
                        severity=ValidationSeverity.AUTO_REPAIRED,
                        stage=PipelineStage.PUBLISHING.value,
                        message=f"自动剥离概念页 concepts/{safe}.md 中的 {len(ghosts)} 个无效双链",
                        target_path=f"concepts/{safe}.md",
                        repair_action="stripped_brackets",
                    )
                )
        pending_writes[i] = (name, cleaned, is_update, brief)

    # Navigation is assembled below; keep the first summary's statements intact.
    if rewrite_summary:
        final_summary, summary_ghosts = strip_ghost_wikilinks(summary, known_targets)
        if summary_ghosts and mode is ValidationMode.LENIENT:
            report_diagnostic(
                DiagnosticItem(
                    code="ghost_wikilinks_stripped",
                    severity=ValidationSeverity.AUTO_REPAIRED,
                    stage=PipelineStage.PUBLISHING.value,
                    message=(
                        f"自动剥离摘要页 summaries/{doc_name}.md 中的 "
                        f"{len(summary_ghosts)} 个无效双链"
                    ),
                    target_path=f"summaries/{doc_name}.md",
                    repair_action="stripped_brackets",
                )
            )
        _write_summary(
            wiki_dir,
            doc_name,
            final_summary,
            doc_type=doc_type,
            description=doc_brief,
            full_text=original_path if doc_type != "short" else None,
        )

    # --- Write concept pages to disk ---
    written_concept_names: list[str] = []
    for name, page_content, is_update, brief in pending_writes:
        safe = _sanitize_concept_name(name)
        try:
            _write_concept(
                wiki_dir,
                name,
                page_content,
                source_file,
                is_update,
                brief=brief,
                preserve_body=is_update,
            )
            written_concept_names.append(safe)
        except Exception as error:
            raise_if_terminal(error)
            if not partial_allowed:
                raise
            logger.warning("Writing concept page concepts/%s.md failed: %s", safe, error)
            report_compile_issue("concept_generation_incomplete")
            report_deferred_page(
                f"concepts/{safe}.md",
                reason=f"写入概念页 concepts/{safe}.md 失败（{type(error).__name__}），已登记待补",
                code="page_deferred",
                stage=PipelineStage.PUBLISHING.value,
            )
    concept_names = written_concept_names

    # Persist accepted aliases without adding a new source contribution.
    for kind, name in sorted(accepted_aliases):
        aliases = plan_aliases.get((kind, name), [])
        if not aliases:
            continue
        check_model_stop()
        path = wiki_dir / kind / f"{name}.md"
        if not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8")
        updated = frontmatter.merge_aliases(text, aliases)
        if updated != text:
            atomic_write_text(path, updated)

    # --- Step 3b: Process related items (code only, no LLM) ---
    sanitized_related = [_sanitize_concept_name(s) for s in related_items]

    # --- Step 3c: Backlink — summary ↔ concepts (code only) ---
    all_concept_slugs = concept_names + sanitized_related
    if all_concept_slugs:
        _backlink_summary(wiki_dir, doc_name, all_concept_slugs)
        _backlink_concepts(wiki_dir, doc_name, concept_names)

    # --- Step 3d: Process entity related items + backlinks (code only) ---
    entity_related_slugs = [
        slug
        for slug in (_sanitize_concept_name(s) for s in entity_related)
        if (wiki_dir / "entities" / f"{slug}.md").is_file()
    ]

    entity_backlink_slugs = entity_names + entity_related_slugs
    if entity_backlink_slugs:
        _backlink_summary_entities(wiki_dir, doc_name, entity_backlink_slugs)
        _backlink_entities(wiki_dir, doc_name, entity_names)

    # --- Step 4: Update index (code only) ---
    _update_index(
        wiki_dir,
        doc_name,
        concept_names,
        doc_brief=doc_brief,
        concept_briefs=concept_briefs_map,
        doc_type=doc_type,
        entity_names=entity_names,
        entity_meta=entity_meta,
    )
