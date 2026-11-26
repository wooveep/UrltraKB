"""Generate selected deferred pages using the already published summary and retained inputs."""

from pathlib import Path, PurePosixPath

from ultrakb import frontmatter
from ultrakb.agent.compile_plan import CompilePlan, CompilePlanError, PlanGroup, parse_compile_plan
from ultrakb.agent.planning_capacity import navigation_messages
from ultrakb.agent.source_windows import CompileSourceWindows
from ultrakb.storage.deferred_compile_inputs import shared_deferred_pages
from ultrakb.storage.knowledge_store import KnowledgeStore
from ultrakb.validation_policy import ValidationMode


def _actions(plan, sanitize):
    for kind in ("concepts", "entities"):
        group = getattr(plan, kind)
        for action in ("create", "update"):
            for item in getattr(group, action):
                yield f"{kind}/{sanitize(item['name'])}.md", kind, action, item


def select_deferred_actions(plan, wiki: Path, paths, sanitize) -> CompilePlan:
    selected = CompilePlan(PlanGroup(), PlanGroup())
    remaining = set(paths)
    for path, kind, action, item in _actions(plan, sanitize):
        if path not in remaining:
            continue
        if (wiki / path).is_file() != (action == "update"):
            raise CompilePlanError(
                f"Page changed since it was deferred: {path}", "deferred_page_changed"
            )
        getattr(getattr(selected, kind), action).append(item)
        remaining.remove(path)
    if remaining:
        raise CompilePlanError(
            f"Plan has no generation actions for: {', '.join(sorted(remaining))}",
            "deferred_page_missing_plan",
        )
    return selected


def _retained_plan(root, base, retained, paths, entity_types, sanitize, parse, *, merge_paths):
    plan = CompilePlan(PlanGroup(), PlanGroup())
    remaining = set(paths)
    store = KnowledgeStore(root, base.identity)
    for kind, response, original_base in retained:
        if kind == "resolved-plan":
            saved = CompilePlan(
                concepts=PlanGroup(**response["concepts"]),
                entities=PlanGroup(**response["entities"]),
            )
        else:
            # Older partial publications retained the accepted raw plan only.
            # Normalize it against its original catalogue, so an intervening
            # human-created page cannot silently turn a create into an update.
            old_files = store.bind(
                publication_id=original_base, view_id=base.publication.view_id
            ).files()
            existing = {
                section: {
                    PurePosixPath(filename).stem
                    for filename in old_files
                    if filename.startswith(section + "/") and filename.endswith(".md")
                }
                for section in ("concepts", "entities")
            }
            saved = parse_compile_plan(
                response,
                parse,
                existing=existing,
                entity_types=frozenset(entity_types),
                sanitize=sanitize,
                policy=ValidationMode.LENIENT,
            )
        for path, section, action, item in _actions(saved, sanitize):
            if path in remaining:
                if action == "create" and path in merge_paths:
                    action = "update"
                getattr(getattr(plan, section), action).append(item)
                remaining.remove(path)
        if not remaining:
            return plan
    return None


async def compile_deferred_document(
    *, base, target, wiki, config, model, bundle, max_concurrency, navigation, paths, retained
):
    from ultrakb.agent.compiler import (
        _SYSTEM_TEMPLATE,
        _close_async_llm_clients,
        _compile_concepts,
        _parse_json,
        _sanitize_concept_name,
        get_agents_md,
        resolve_entity_types,
    )

    root, name = base.root, target.doc_name
    doc_type = "pageindex" if navigation is not None else "short"
    summary = (wiki / "summaries" / f"{name}.md").read_text(encoding="utf-8")
    parts = frontmatter.split(summary)
    metadata = frontmatter.parse(summary)
    body = parts[1] if parts else summary
    types = resolve_entity_types(config)
    system = {
        "role": "system",
        "content": _SYSTEM_TEMPLATE.format(
            schema_md=get_agents_md(wiki), language=config.get("language", "en")
        ),
    }
    windows = CompileSourceWindows(
        wiki,
        name,
        navigation=navigation["structure"] if navigation else None,
        kb_dir=root,
        view_id=base.publication.view_id,
    )
    original = None
    compact = None
    if navigation is None:
        original = windows.current_original_message()
        document = original
    else:
        document, compact = navigation_messages(name, navigation["doc_id"], navigation["structure"])

    saved = _retained_plan(
        base.root,
        base,
        retained,
        paths,
        types,
        _sanitize_concept_name,
        _parse_json,
        merge_paths=shared_deferred_pages(base, target, paths),
    )
    try:
        await _compile_concepts(
            wiki,
            root,
            model,
            system,
            document,
            body,
            name,
            max_concurrency,
            doc_type=doc_type,
            doc_brief=str(metadata.get("description") or ""),
            entity_types=types,
            bundle=bundle,
            source_windows=windows,
            current_original=original,
            compact_doc_msg=compact,
            retry_paths=paths,
            retained_plan=saved,
        )
    finally:
        await _close_async_llm_clients()
