"""Local lexical/Wiki pre-filter + ConDB candidate selection; pinned reader supplies evidence."""

from __future__ import annotations

import json
import re
import threading
from pathlib import PurePosixPath
from typing import Any

from ultrakb import frontmatter
from ultrakb.application.query_views import QuerySelection, QueryView, read_selected_file
from ultrakb.context.condb_llm import ConDBLLMAdapter, RetrievalFailure
from ultrakb.context.projection import ensure_projection, fingerprint
from ultrakb.llm_execution import CompletionExecutor, StageBudgetExceeded, raise_if_terminal
from ultrakb.source_search import (
    SourceSearch,
    extract_query_terms,
    is_high_confidence_local_hit,
    score_local_candidates,
    search_units,
)

LOCAL_PREFILTER_DOC_LIMIT = 15
CONDB_LARGE_KB_MAX_TURNS = 3
CONDB_PRUNE_TOP_DOCS = 15
DEFAULT_SELECT_K = 6
MAX_WIKI_HITS = 4

_WIKI_PREFIXES = ("summaries/", "concepts/", "entities/")
_WIKI_KIND_BY_DIR = {
    "summaries": "derived_summary",
    "concepts": "derived_concept",
    "entities": "derived_entity",
}


class _PrunedTreeStorage:
    """Read-only storage proxy that prunes root children to pre-filtered candidate subtrees."""

    def __init__(self, inner: Any, root_id: str, allowed_root_children: set[str]) -> None:
        self._inner = inner
        self._root_id = root_id
        self._allowed = allowed_root_children

    def get_children(self, tree_id: str, node_id: str) -> list[Any]:
        children = self._inner.get_children(tree_id, node_id)
        if node_id == self._root_id and self._allowed:
            pruned = [
                child for child in children if getattr(child, "node_id", None) in self._allowed
            ]
            if pruned:
                return pruned
        return children

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _extract_wiki_title_and_excerpt(path: str, text: str) -> tuple[str, str]:
    """Extract display title and concise first-paragraph excerpt from a published Wiki page."""
    metadata = frontmatter.parse(text)
    parts = frontmatter.split(text)
    body = parts[1] if parts is not None else text
    title = str(metadata.get("title") or "").strip()
    description = str(metadata.get("description") or "").strip()
    heading = ""
    paragraph_lines: list[str] = []
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line:
            if paragraph_lines:
                break
            continue
        if line.startswith("#"):
            if not heading:
                heading = re.sub(r"^#{1,6}\s*", "", line).strip()
            continue
        if line.startswith("---"):
            continue
        paragraph_lines.append(line)
    resolved_title = title or heading or PurePosixPath(path).stem
    first_para = " ".join(paragraph_lines)
    if description and first_para and description.casefold() not in first_para.casefold():
        excerpt = f"{description} — {first_para}"
    else:
        excerpt = description or first_para
    return resolved_title, excerpt[:320]


def _scan_wiki_candidates(
    view: QueryView, question: str
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    """Score published summaries/, concepts/, and entities/ pages locally with 0 LLM calls."""
    from ultrakb.source_context import original_paths

    candidates: list[dict[str, Any]] = []
    for path in sorted(view.files):
        if not path.startswith(_WIKI_PREFIXES) or not path.endswith(".md"):
            continue
        data = read_selected_file(view, path)
        text = data.decode("utf-8", errors="replace")
        title, excerpt = _extract_wiki_title_and_excerpt(path, text)
        directory = path.partition("/")[0]
        candidates.append(
            {
                "path": path,
                "title": title,
                "text": excerpt,
                "content_kind": _WIKI_KIND_BY_DIR.get(directory, "generated_content"),
                "data": data,
            }
        )
    if not candidates:
        return [], {}
    ranked = score_local_candidates(question, candidates)
    wiki_hits: list[dict[str, Any]] = []
    source_boosts: dict[str, float] = {}
    for row in ranked:
        if row["score"] <= 0.0:
            break
        cand = row["candidate"]
        try:
            originals = list(original_paths(view, cand["path"], cand["data"]))
        except ValueError:
            originals = []
        boost = min(2.0, row["score"] * 0.35)
        for orig in originals:
            source_boosts[orig] = max(source_boosts.get(orig, 0.0), boost)
        if len(wiki_hits) < MAX_WIKI_HITS:
            wiki_hits.append(
                {
                    "path": cand["path"],
                    "title": cand["title"],
                    "content_kind": cand["content_kind"],
                    "excerpt": cand["text"][:240],
                    "score": round(row["score"], 4),
                    "reading_action": {"tool": "read_file", "arguments": {"path": cand["path"]}},
                    "original_sources": originals,
                }
            )
    return wiki_hits, source_boosts


def _collect_navigation_leaves(tree: Any) -> tuple[list[dict[str, Any]], int]:
    """Traverse the published navigation tree locally to gather leaves & root doc count."""
    root_children = tree.children(tree.root_id)
    leaves: list[dict[str, Any]] = []
    for root_child in root_children:
        root_child_id = root_child["node_id"]
        stack: list[tuple[dict[str, Any], list[str]]] = [(root_child, [])]
        while stack:
            node, ancestors = stack.pop()
            node_title = str(node.get("title") or "")
            path_titles = [*ancestors, node_title] if node_title else list(ancestors)
            attrs = node.get("attrs") or {}
            if reference := attrs.get("source_ref"):
                leaves.append(
                    {
                        "node_id": node["node_id"],
                        "root_child_id": root_child_id,
                        "title": " / ".join(path_titles),
                        "source_ref": reference,
                    }
                )
                continue
            children = tree.children(node["node_id"])
            for child in reversed(children):
                stack.append((child, path_titles))
    doc_names = {leaf["source_ref"].get("doc_name") for leaf in leaves if leaf.get("source_ref")}
    doc_count = len(doc_names) if doc_names else len(root_children)
    return leaves, doc_count


def _source_selection_identity(reference: dict) -> str:
    return fingerprint(
        {
            key: reference.get(key)
            for key in (
                "path",
                "source_revision_id",
                "content_digest",
                "unit_revision_id",
                "native_location",
            )
        }
    )


class KnowledgeRetrieval:
    def __init__(self, selection: QuerySelection, executor: CompletionExecutor, *, images=None):
        self.selection, self.executor = selection, executor
        self._guard = threading.Lock()
        self.images = images
        self._source_indexes: dict[tuple[str, str, str], SourceSearch] = {}

    def ensure_projection(self):
        credentials = self.executor.bindings.credentials()
        identity = {
            **self.executor.bindings.public_identity(),
            "endpoint": fingerprint(credentials.base_url),
        }
        return ensure_projection(self.selection, identity)

    def search(self, question: str) -> dict:
        if not question.strip():
            raise ValueError("Enter a knowledge search question")
        self.executor.policy.check()
        with self._guard:
            return self._search(question)

    def _search(self, question: str) -> dict:
        key, cached = None, None
        before = self.executor.calls
        try:
            projection = self.ensure_projection()
            key = fingerprint(
                {
                    "projection": projection.key,
                    "question": question,
                    "strategy": "local_prefilter_beam",
                    "beam_size": 3,
                    "select_k": DEFAULT_SELECT_K,
                    "max_turns": CONDB_LARGE_KB_MAX_TURNS,
                    "role_policy": self.executor.fingerprint,
                }
            )
            cached = self.executor.request_cache.get(key)
            if isinstance(cached, RetrievalFailure):
                raise cached
            if cached is None:
                refs, wiki_hits, retrieval_mode = self._query_refs(projection, question)
                self.executor.policy.check()
                self.executor.request_cache[key] = (refs, wiki_hits, retrieval_mode)
            else:
                if isinstance(cached, tuple) and len(cached) == 3:
                    refs, wiki_hits, retrieval_mode = cached
                else:
                    refs, wiki_hits, retrieval_mode = cached, [], "cached"
            allocation = self.executor.request_cache.setdefault(
                "knowledge_context", {"tokens": 0, "returned": set()}
            )
            hits, remaining = [], 6000 - allocation["tokens"]
            measure = self.executor.question_capacity
            if measure is None:
                raise ValueError("Knowledge context requires captured model capacity")
            from ultrakb.application.execution import activity, current_execution

            with activity("reading"):
                # A navigation title is not a distinct evidence identity.
                refs = list(
                    {
                        _source_selection_identity(reference): reference for reference in refs
                    }.values()
                )
                verified = {}
                for number, reference in enumerate(refs):
                    self.executor.policy.check()
                    path = reference["path"]
                    view = self.selection.views[0]
                    if view.files.get(path) != reference["content_digest"] or (
                        view.source_revisions_by_path.get(path) != reference["source_revision_id"]
                    ):
                        raise ValueError("Candidate belongs to a different source revision")
                    if path not in verified:
                        verified[path] = read_selected_file(view, path)
                    identity = _source_selection_identity(reference)
                    if identity in allocation["returned"]:
                        from ultrakb.source_reading import native_source, reading_action

                        hit = {
                            **reference,
                            "coverage": "already_returned",
                            "reading_action": reading_action(
                                native_source(view, path, data=verified[path]),
                                reference["native_location"],
                            ),
                        }
                    else:
                        # Reserve a share for each complementary candidate; unused space
                        # naturally becomes available to the remaining candidates.
                        hit = self._read(
                            reference,
                            data=verified[path],
                            token_budget=remaining // (len(refs) - number),
                        )
                    tokens = measure.payload_tokens(hit)
                    if tokens <= remaining:
                        hits.append(hit)
                        remaining -= tokens
                        allocation["tokens"] += tokens
                        if hit.get("content"):
                            allocation["returned"].add(identity)
                    else:
                        from ultrakb.source_reading import native_source, reading_action

                        # The automatic evidence allocation is exhausted, not the
                        # source. Native actions still pass the whole-question
                        # capacity gate at the query-tool boundary.
                        hits.append(
                            {
                                "path": path,
                                "coverage": "context_allocation_exhausted",
                                "reading_action": reading_action(
                                    native_source(view, path, data=verified[path]),
                                    reference["native_location"],
                                ),
                            }
                        )
                if execution := current_execution():
                    execution.record_reads({"hits": hits})
            return {
                "status": "completed",
                "hits": hits,
                "wiki_hits": wiki_hits,
                "retrieval_mode": retrieval_mode,
                "coverage": "selected_candidates",
                "cache_hit": cached is not None,
                "context_tokens": sum(measure.payload_tokens(hit) for hit in hits),
                "question_context_tokens": allocation["tokens"],
                "diagnostics": [
                    "Candidates are partial coverage; missing hits do not prove absence"
                ],
                "stage_sends": self.executor.stage_calls,
            }
        except Exception as error:
            raise_if_terminal(error)
            from ultrakb.llm_execution import AnswerReserveReached
            from ultrakb.storage.navigation_store import RecoveryRequired

            if isinstance(error, RecoveryRequired):
                return {
                    "status": "recovery_required",
                    "reason_code": error.code,
                    "hits": [],
                    "coverage": "unavailable",
                    "cache_hit": False,
                    "consumed_sends": self.executor.calls - before,
                    "repair_action": {
                        "operation": "repair_navigation",
                        "publication_id": self.selection.views[0].scope.publication_id,
                    },
                    "diagnostics": [str(error)],
                    "stage_sends": self.executor.stage_calls,
                }

            if key and isinstance(error, RetrievalFailure) and cached is None:
                error.consumed_sends = self.executor.calls - before
                self.executor.request_cache[key] = error
            return {
                "status": "budget_exhausted"
                if isinstance(error, StageBudgetExceeded)
                else "evidence_rejected"
                if "changed after selection" in str(error)
                else "degraded",
                "hits": [],
                "reason_code": error.code
                if isinstance(error, RetrievalFailure)
                else "answer_finish_reserved"
                if isinstance(error, AnswerReserveReached)
                else (
                    "retrieval_budget_exhausted"
                    if isinstance(error, StageBudgetExceeded)
                    else "retrieval_failed"
                ),
                "cache_hit": isinstance(cached, RetrievalFailure),
                "consumed_sends": error.consumed_sends
                if isinstance(error, RetrievalFailure)
                else self.executor.calls - before,
                "reading_action": {"tool": "read_file", "arguments": {"path": "index.md"}},
                "coverage": "limited",
                "diagnostics": [
                    str(error),
                    "Continue with read_file(index.md) and original readers",
                ],
                "stage_sends": self.executor.stage_calls,
            }

    def _source_search_boosts(
        self, view: QueryView, leaves: list[dict[str, Any]], question: str
    ) -> dict[tuple[str, str], float]:
        """Run zero-LLM SourceSearch over original units for small KBs to catch body matches."""
        _, query_terms, query_phrases = extract_query_terms(question)
        search_terms = list(dict.fromkeys([*query_phrases, *query_terms]))[:12]
        if not search_terms:
            return {}
        boosts: dict[tuple[str, str], float] = {}
        seen_paths: set[str] = set()
        for leaf in leaves:
            ref = leaf["source_ref"]
            path = ref["path"]
            if path in seen_paths or path not in view.files:
                continue
            seen_paths.add(path)
            digest = view.files[path]
            cache_key = (view.view_id, path, digest)
            index = self._source_indexes.get(cache_key)
            if index is None:
                data = read_selected_file(view, path)
                raw = json.loads(data) if path.endswith(".json") else data.decode("utf-8")
                index = SourceSearch(raw)
                self._source_indexes[cache_key] = index
            for rank, hit in enumerate(search_units(index, search_terms)[:4]):
                loc_key = json.dumps(hit["location"], sort_keys=True, ensure_ascii=False)
                score = 2.0 + len(hit.get("matched_terms", ())) * 1.5 - rank * 0.25
                boosts[(path, loc_key)] = max(boosts.get((path, loc_key), 0.0), score)
        return boosts

    def _select_local_refs(
        self,
        ranked: list[dict[str, Any]],
        *,
        select_k: int = DEFAULT_SELECT_K,
    ) -> list[dict[str, Any]]:
        """Pick Top-K distinct source references; when all scores are 0, cover distinct docs."""
        positive = [row for row in ranked if row["score"] > 0.0]
        if positive:
            return [row["candidate"]["source_ref"] for row in positive[:select_k]]
        # Cross-lingual or zero-overlap small-KB fallback: cover distinct docs first.
        chosen: list[dict[str, Any]] = []
        seen_docs: set[str] = set()
        for row in ranked:
            ref = row["candidate"]["source_ref"]
            doc = ref.get("doc_name", "")
            if doc not in seen_docs:
                seen_docs.add(doc)
                chosen.append(ref)
                if len(chosen) >= select_k:
                    return chosen
        for row in ranked:
            ref = row["candidate"]["source_ref"]
            if ref not in chosen:
                chosen.append(ref)
                if len(chosen) >= select_k:
                    break
        return chosen

    def _query_refs(self, projection, question: str) -> tuple[list[dict], list[dict], str]:
        view = self.selection.views[0]
        bound = view.scope.knowledge
        if bound is None:
            raise ValueError("Knowledge retrieval requires a main-store publication")
        wiki_hits, wiki_source_boosts = _scan_wiki_candidates(view, question)

        with bound.navigation() as tree:
            if tree.revision.tree_id != projection.tree_id:
                from ultrakb.storage.navigation_store import RecoveryRequired

                raise RecoveryRequired("Retrieval requires this publication's exact navigation")

            leaves, doc_count = _collect_navigation_leaves(tree)
            if not leaves:
                return [], wiki_hits, "local_prefilter"

            unit_boosts = (
                self._source_search_boosts(view, leaves, question)
                if doc_count <= LOCAL_PREFILTER_DOC_LIMIT
                else {}
            )
            candidates = []
            for leaf in leaves:
                ref = leaf["source_ref"]
                path = ref["path"]
                loc_key = json.dumps(
                    ref.get("native_location", {}), sort_keys=True, ensure_ascii=False
                )
                boost = wiki_source_boosts.get(path, 0.0) + unit_boosts.get((path, loc_key), 0.0)
                candidates.append(
                    {
                        "title": leaf["title"],
                        "text": f"{ref.get('doc_name', '')} {leaf['title']}",
                        "boost": boost,
                        "root_child_id": leaf["root_child_id"],
                        "source_ref": ref,
                    }
                )

            ranked = score_local_candidates(question, candidates)

            # Small KB (<= 15 docs) or high-confidence lexical match: 0 ConDB LLM calls.
            if doc_count <= LOCAL_PREFILTER_DOC_LIMIT or is_high_confidence_local_hit(ranked):
                return (
                    self._select_local_refs(ranked, select_k=DEFAULT_SELECT_K),
                    wiki_hits,
                    ("local_prefilter"),
                )

            # Large KB (> 15 docs) with low local confidence: prune tree to top candidate
            # subtrees and reduce ConDB beam search max_turns from 8 to 3.
            top_root_ids: list[str] = []
            for row in ranked:
                rid = row["candidate"]["root_child_id"]
                if rid not in top_root_ids:
                    top_root_ids.append(rid)
                    if len(top_root_ids) >= CONDB_PRUNE_TOP_DOCS:
                        break

            options = {
                "llm": ConDBLLMAdapter(self.executor, "knowledge_retrieval"),
                "strategy": "beam",
                "beam_size": 3,
                "select_k": DEFAULT_SELECT_K,
                "max_turns": CONDB_LARGE_KB_MAX_TURNS,
                "cache_enabled": False,  # Request results have their own cache.
            }
            if hasattr(tree, "_client") and top_root_ids:
                from contextdb import ConDB

                pruned_storage = _PrunedTreeStorage(
                    tree._client.storage, tree.root_id, set(top_root_ids)
                )
                result = ConDB(storage=pruned_storage).query(
                    tree.revision.tree_id, question, **options
                )
            else:
                result = tree.query(question, **options)

            refs = []
            for identity in result.node_ids:
                node = tree.node(identity)
                if node and (reference := (node.get("attrs") or {}).get("source_ref")):
                    refs.append(reference)
            return refs, wiki_hits, "condb_beam"

    def _read(
        self, reference: dict, *, data: bytes | None = None, token_budget: int | None = None
    ) -> dict:
        from ultrakb.agent.evidence_payload import project_evidence
        from ultrakb.original_context import original_context
        from ultrakb.source_reading import native_source, reading_action

        view = self.selection.views[0]
        path = reference["path"]
        if view.files.get(path) != reference["content_digest"] or (
            view.source_revisions_by_path.get(path) != reference["source_revision_id"]
        ):
            raise ValueError("Candidate belongs to a different source revision")
        if data is None:
            data = read_selected_file(view, path)
        location = reference["native_location"]
        source = native_source(view, path, data=data)
        raw = json.loads(data) if path.endswith(".json") else data.decode("utf-8")
        if path.endswith(".content.json"):
            assert isinstance(raw, dict)
            from ultrakb.block_package import read_block_selection
            from ultrakb.text_source import read_text_selection
            from ultrakb.workbooks.selection import select_cells

            if "blocks" in location:
                selected = read_block_selection(raw, location["blocks"])
            else:
                selected = read_text_selection(raw, location.get("chars"))
                if "cells" in location:
                    selected = select_cells(selected, location["cells"])
        elif path.endswith(".json"):
            from ultrakb.source_pages import read_page_selection

            selected = read_page_selection(raw, location["pages"])
            if selected["diagnostics"]:
                raise ValueError("Candidate native pages are outside the frozen source")
        else:
            a, b = map(int, location["chars"].split(":"))
            selected = {"content": raw[a:b], "source_spans": [[a, b]]}

        action = reading_action(source, location)

        def assemble(window):
            result = {
                **reference,
                **window,
                "source_context": original_context(source, raw, location, selected=window),
                "reading_action": action,
                "content_kind": "original_source",
                "range_complete": window.get("coverage") == "complete",
            }
            if source_interp := source.get("interpretation"):
                result["interpretation"] = source_interp
            if window.get("continuation") is not None:
                result["continuation_action"] = reading_action(
                    source, {**location, "offset": window["continuation"]}
                )
            if self.images and "units" in window:
                result["image_coverage"] = self.images.listed(source, window["units"])
            return result

        measure = self.executor.question_capacity
        fits = None
        if token_budget is not None:
            if measure is None:
                raise ValueError("Knowledge context requires captured model capacity")

            def fits(window):
                return measure.payload_tokens(assemble(window)) <= token_budget

        return assemble(project_evidence(selected, fits=fits))
