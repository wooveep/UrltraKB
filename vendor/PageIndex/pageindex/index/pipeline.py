# pageindex/index/pipeline.py
from __future__ import annotations

from ..parser.protocol import ContentNode, ParsedDocument


def detect_strategy(nodes: list[ContentNode]) -> str:
    """Determine which indexing strategy to use based on node data."""
    if not nodes:
        # No content at all (e.g. an empty/whitespace-only source file) ->
        # level_based's build_tree_from_levels([]) returns an empty structure
        # immediately with zero LLM calls. content_based's TOC-detection
        # pipeline needs real page content; on an empty page_list it wastes an
        # LLM call and then still raises, for no benefit.
        return "level_based"
    if any(n.level is not None for n in nodes):
        return "level_based"
    return "content_based"


def build_tree_from_levels(nodes: list[ContentNode]) -> list[dict]:
    """Strategy 0: Build tree from explicit level information.
    Adapted from pageindex/page_index_md.py:build_tree_from_nodes."""
    stack = []
    root_nodes = []

    for node in nodes:
        tree_node = {
            "title": node.title or "",
            "text": node.content,
            "line_num": node.index,
            "nodes": [],
        }
        current_level = node.level or 1

        while stack and stack[-1][1] >= current_level:
            stack.pop()

        if not stack:
            root_nodes.append(tree_node)
        else:
            parent_node, _ = stack[-1]
            parent_node["nodes"].append(tree_node)

        stack.append((tree_node, current_level))

    return root_nodes


def _run_async(coro):
    """Run an async coroutine, handling the case where an event loop is already running."""
    import asyncio
    import concurrent.futures
    import contextvars
    # Only the detection is guarded — NOT the run. If the coroutine's own work
    # raises RuntimeError, letting it fall into `except RuntimeError` here would
    # misfire the "no running loop" branch and mask the real error behind a
    # bogus "asyncio.run() cannot be called from a running event loop".
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # No running loop -- drive the coroutine directly.
        return asyncio.run(coro)
    # Already inside an event loop -- run in a separate thread so we don't nest
    # asyncio.run. Copy the current context so ContextVar-based settings (e.g.
    # the max_concurrency_scope override set by build_index) propagate into the
    # worker thread; .result() re-raises the worker's real exception unchanged.
    ctx = contextvars.copy_context()
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(ctx.run, asyncio.run, coro).result()


def build_index(parsed: ParsedDocument, model: str = None, opt=None) -> dict:
    """Main entry point: ParsedDocument -> tree structure dict.
    Routes to the appropriate strategy and runs enhancement."""
    from ..llm import llm_client_scope
    from .node_batches import node_batch_scope
    from ..config import IndexConfig, llm_params_scope, max_concurrency_scope, usage_observer_scope
    from .utils import (
        add_node_text,
        create_clean_structure_for_description,
        generate_doc_description,
        generate_summaries_for_structure,
        remove_structure_text,
        write_node_id,
    )

    if opt is None:
        opt = IndexConfig(model=model) if model else IndexConfig()

    # Scope the per-index concurrency cap AND llm kwargs to THIS call only (per
    # thread/async context), so concurrent indexing of other documents isn't
    # affected and a one-off value never sticks as the process default.
    with max_concurrency_scope(getattr(opt, "max_concurrency", None)), \
         llm_params_scope(getattr(opt, "llm_params", None)), \
         usage_observer_scope(getattr(opt, "usage_observer", None)), \
         node_batch_scope(getattr(opt, "node_batch_size", 8)), \
         llm_client_scope(opt.llm_client, required=opt.require_llm_client):
        nodes = parsed.nodes
        policy = None
        if (parsed.metadata or {}).get("unit_kind") == "block":
            from .block_policy import BlockPolicy
            policy = BlockPolicy(parsed.metadata)
        elif (parsed.metadata or {}).get("notes_policy"):
            from .page_parts_policy import PagePartsPolicy
            policy = PagePartsPolicy(parsed.metadata)
            policy.require_navigation_text()
        strategy = "content_based" if policy else detect_strategy(nodes)

        runtime = opt.llm_client
        retained = getattr(runtime, "stage_result", None)
        navigation_key = "navigation"
        if strategy == "content_based" and policy is None:
            from .physical_sections import PHYSICAL_NAVIGATION_POLICY
            navigation_key += ":" + PHYSICAL_NAVIGATION_POLICY
        structure = retained(navigation_key) if retained else None
        if structure is None:
            if strategy == "level_based":
                structure = build_tree_from_levels(nodes)
                # For level-based, text is already in the tree nodes
            elif policy is None and (parsed.metadata or {}).get("pdf_outline"):
                import copy
                structure = copy.deepcopy(parsed.metadata["pdf_outline"])
            else:
                # Strategies 1-3: convert ContentNode list to page_list format for existing pipeline
                page_list = [(n.content, n.tokens) for n in nodes]
                index_pages = page_list
                if policy:
                    from ..tokens import count_tokens
                    index_pages = [(policy.render(i), count_tokens(policy.render(i), model))
                                   for i in range(1, len(nodes) + 1)]
                structure = _run_async(_content_based_pipeline(index_pages, opt, **({"policy": policy} if policy else {})))

            if retained:
                retained(navigation_key, structure)
        if strategy != "level_based":
            page_list = [(n.content, n.tokens) for n in nodes]

        # Unified enhancement
        if opt.if_add_node_id:
            write_node_id(structure)

        if strategy != "level_based":
            if opt.if_add_node_text or opt.if_add_node_summary:
                add_node_text(structure, page_list)

        if opt.if_add_node_summary:
            _run_async(generate_summaries_for_structure(structure, model=opt.model))

        result = {
            "doc_name": parsed.doc_name,
            "structure": structure,
        }
        from .physical_fallback import has_coarse_navigation
        if has_coarse_navigation(structure):
            result['navigation_status'] = 'coarse'

        if opt.if_add_doc_description:
            try:
                clean_structure = create_clean_structure_for_description(structure)
                result["doc_description"] = generate_doc_description(clean_structure, model=opt.model)
                result["doc_description_status"] = "completed"
            except Exception as error:
                deferred = getattr(runtime, "may_defer", lambda error: False)
                if not deferred(error):
                    raise
                result["doc_description"] = parsed.doc_name
                result["doc_description_status"] = "pending"
                if retained:
                    retained("description-pending", {"error_type": type(error).__name__})

        # 'text' is populated for level_based (Markdown, always) or for
        # content_based when if_add_node_text/if_add_node_summary requested it.
        # Strip it LAST, for BOTH strategies, unless explicitly requested —
        # otherwise a default index leaks each node's full text into
        # get_document_structure / storage, inconsistent with
        # if_add_node_text=False, the README, and the legacy md_to_tree. Skip
        # the walk entirely when text was never added in the first place
        # (content_based with if_add_node_text=if_add_node_summary=False) —
        # there's nothing to strip.
        text_present = strategy == "level_based" or opt.if_add_node_text or opt.if_add_node_summary
        if text_present and not opt.if_add_node_text:
            remove_structure_text(structure)

        return result


class _NullLogger:
    """Minimal logger that satisfies the tree_parser interface without writing files."""
    def info(self, message, **kwargs): pass
    def error(self, message, **kwargs): pass
    def debug(self, message, **kwargs): pass


async def _content_based_pipeline(page_list, opt, policy=None):
    """Strategies 1-3: delegates to the existing PDF pipeline from pageindex/page_index.py.

    The page_list is already in the format expected by tree_parser:
    [(page_text, token_count), ...]
    """
    from .page_index import tree_parser

    logger = _NullLogger()
    from ..errors import IndexQualityError
    try:
        structure = await tree_parser(page_list, opt, doc=None, logger=logger, **({"policy": policy} if policy else {}))
    except IndexQualityError as error:
        if policy:
            raise
        from .physical_fallback import retain_coarse_navigation
        from .physical_sections import document_range_entry
        from .utils import post_processing
        structure = post_processing([document_range_entry(page_list)], len(page_list))
        retain_coarse_navigation(structure[0], error)
    return structure
