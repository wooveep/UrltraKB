"""Verified native PDF outline extraction for PageIndex fast-path indexing."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Sequence

_SPACE_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)
_PREFIX_NUM_RE = re.compile(
    r"^(?:第?[0-9一二三四五六七八九十百千]+[章节篇部部分条款]?\s*|[0-9]+(?:\.[0-9]+)*\s*)"
)


@dataclass(frozen=True)
class _TocEntry:
    level: int
    title: str
    page: int


def _normalize_for_match(text: str) -> str:
    cleaned = _SPACE_RE.sub("", text.strip().lower())
    cleaned = _PUNCT_RE.sub("", cleaned)
    return cleaned


def _title_matches_page(title: str, page_texts: Sequence[str], page: int) -> bool:
    """Verify whether ``title`` appears on ``page`` (1-based) or an adjacent page."""
    raw_norm = _normalize_for_match(title)
    stripped = _normalize_for_match(_PREFIX_NUM_RE.sub("", title))
    candidates = [c for c in (stripped, raw_norm) if len(c) >= 2]
    if not candidates:
        return True  # Short numeric/symbol title cannot reliably fail text check
    num_pages = len(page_texts)
    nearby = [
        _normalize_for_match(page_texts[idx - 1])
        for idx in (page, page - 1, page + 1)
        if 1 <= idx <= num_pages
    ]
    combined = "\n".join(nearby)
    for cand in candidates:
        if cand in combined:
            return True
        if len(cand) >= 6 and (cand[:6] in combined or cand[-6:] in combined):
            return True
    # Token overlap fallback for spaced Latin titles / minor OCR diffs
    tokens = [tok for tok in re.split(r"[\s\-_/.,:;()\[\]]+", title.lower()) if len(tok) >= 3]
    if tokens:
        raw_nearby = " ".join(
            page_texts[idx - 1].lower()
            for idx in (page, page - 1, page + 1)
            if 1 <= idx <= num_pages
        )
        hits = sum(1 for tok in tokens if tok in raw_nearby)
        if hits >= max(1, (len(tokens) + 1) // 2):
            return True
    return False


def _subdivide_large_leaf(node: dict[str, Any], max_pages_per_leaf: int) -> None:
    """Split oversized leaf nodes so summaries and compile windows stay compact."""
    children = node.get("nodes")
    if children:
        for child in children:
            _subdivide_large_leaf(child, max_pages_per_leaf)
        return
    start = int(node["start_index"])
    end = int(node["end_index"])
    if max_pages_per_leaf <= 0 or (end - start + 1) <= max_pages_per_leaf:
        return
    parts: list[dict[str, Any]] = []
    base_code = str(node.get("structure") or "1")
    parent_id = node.get("source_node_id")
    part_idx = 1
    cur = start
    while cur <= end:
        part_end = min(end, cur + max_pages_per_leaf - 1)
        code = f"{base_code}.{part_idx}"
        title = f"{node['title']} (Part {part_idx})"
        identity = {
            "parent": parent_id,
            "position": {"page": cur, "section": code, "title": title},
        }
        parts.append(
            {
                "title": title,
                "start_index": cur,
                "end_index": part_end,
                "structure": code,
                "title_origin": "pdf_outline",
                "source_node_id": hashlib.sha256(
                    json.dumps(identity, sort_keys=True).encode()
                ).hexdigest()[:24],
            }
        )
        cur = part_end + 1
        part_idx += 1
    node["nodes"] = parts


def _assign_structures_and_ids(
    nodes: list[dict[str, Any]],
    *,
    prefix: str = "",
    parent_id: str | None = None,
) -> None:
    for idx, node in enumerate(nodes, start=1):
        code = f"{prefix}.{idx}" if prefix else str(idx)
        node["structure"] = code
        identity = {
            "parent": parent_id,
            "position": {"page": node["start_index"], "section": code, "title": node["title"]},
        }
        node["source_node_id"] = hashlib.sha256(
            json.dumps(identity, sort_keys=True).encode()
        ).hexdigest()[:24]
        children = node.get("nodes")
        if children:
            _assign_structures_and_ids(children, prefix=code, parent_id=node["source_node_id"])


def _build_tree_from_entries(
    entries: list[_TocEntry],
    num_pages: int,
    *,
    max_pages_per_leaf: int,
) -> list[dict[str, Any]]:
    # Compute end_index for each entry from the next entry at the same or higher level.
    end_pages: list[int] = [num_pages] * len(entries)
    for i, entry in enumerate(entries):
        end_page = num_pages
        for j in range(i + 1, len(entries)):
            if entries[j].level <= entry.level:
                next_page = entries[j].page
                end_page = next_page - 1 if next_page > entry.page else entry.page
                break
        end_pages[i] = max(entry.page, min(num_pages, end_page))

    roots: list[dict[str, Any]] = []
    stack: list[tuple[int, dict[str, Any]]] = []
    for entry, end_page in zip(entries, end_pages):
        node: dict[str, Any] = {
            "title": entry.title,
            "start_index": entry.page,
            "end_index": end_page,
            "title_origin": "pdf_outline",
            "nodes": [],
        }
        while stack and stack[-1][0] >= entry.level:
            stack.pop()
        if not stack:
            roots.append(node)
        else:
            stack[-1][1]["nodes"].append(node)
        stack.append((entry.level, node))

    if roots and roots[0]["start_index"] > 1:
        roots.insert(
            0,
            {
                "title": "Front Matter",
                "start_index": 1,
                "end_index": roots[0]["start_index"] - 1,
                "title_origin": "pdf_outline",
                "nodes": [],
            },
        )
    if roots and roots[-1]["end_index"] < num_pages:
        roots[-1]["end_index"] = num_pages

    def _finalize(node: dict[str, Any]) -> None:
        children = node.get("nodes") or []
        if not children:
            node.pop("nodes", None)
            return
        for child in children:
            _finalize(child)
        node["end_index"] = max(node["end_index"], children[-1]["end_index"])
        node["start_index"] = min(node["start_index"], children[0]["start_index"])

    for root in roots:
        _finalize(root)
    _assign_structures_and_ids(roots)
    if max_pages_per_leaf > 0:
        for root in roots:
            _subdivide_large_leaf(root, max_pages_per_leaf)
    return roots


def extract_verified_pdf_outline(
    pdf_bytes: bytes,
    page_texts: Sequence[str],
    *,
    max_pages_per_leaf: int = 20,
    min_entries: int = 3,
    min_coverage_ratio: float = 0.5,
    min_match_ratio: float = 0.5,
) -> list[dict[str, Any]] | None:
    """Extract and verify embedded PDF bookmarks into a PageIndex tree.

    Returns ``None`` whenever bookmarks are absent, malformed, non-monotonic,
    poorly covering, or disagree with extracted page text, causing PageIndex to
    fall back seamlessly to its LLM-based TOC discovery pipeline.
    """
    if not pdf_bytes or not pdf_bytes.startswith(b"%PDF-") or not page_texts:
        return None
    import pymupdf

    num_pages = len(page_texts)
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        if len(doc) != num_pages:
            return None
        raw_toc = doc.get_toc(simple=True)
    finally:
        doc.close()

    if not raw_toc:
        return None

    entries: list[_TocEntry] = []
    for row in raw_toc:
        if not isinstance(row, (list, tuple)) or len(row) < 3:
            continue
        level, title, page = row[0], row[1], row[2]
        if type(level) is not int or level < 1 or type(page) is not int:
            continue
        if not isinstance(title, str) or not title.strip():
            continue
        if not (1 <= page <= num_pages):
            continue
        entries.append(_TocEntry(level=level, title=_SPACE_RE.sub(" ", title.strip()), page=page))

    if len(entries) < min_entries:
        return None

    # Monotonicity guardrail: >= 90% of transitions must be non-decreasing.
    non_decreasing = sum(
        1 for i in range(1, len(entries)) if entries[i].page >= entries[i - 1].page
    )
    if non_decreasing / max(1, len(entries) - 1) < 0.9:
        return None

    # Filter out isolated backward jumps while preserving valid monotonic entries.
    monotonic: list[_TocEntry] = []
    max_seen_page = 0
    for entry in entries:
        if entry.page < max_seen_page:
            continue
        max_seen_page = entry.page
        monotonic.append(entry)

    if len(monotonic) < min_entries:
        return None

    # Coverage guardrail: outline should start near the beginning and reach well
    # into the document (remembering the last bookmark marks the last chapter's
    # start page, not its end page).
    if num_pages >= 4:
        if monotonic[-1].page / num_pages < min_coverage_ratio:
            return None
        if monotonic[0].page > max(10, int(num_pages * 0.35)):
            return None

    # Text verification guardrail: sample up to 12 evenly spaced entries.
    sample_count = min(12, len(monotonic))
    step = max(1, len(monotonic) // sample_count)
    samples = [monotonic[min(len(monotonic) - 1, idx * step)] for idx in range(sample_count)]
    matches = sum(1 for item in samples if _title_matches_page(item.title, page_texts, item.page))
    if (matches / len(samples)) < min_match_ratio:
        return None

    return _build_tree_from_entries(monotonic, num_pages, max_pages_per_leaf=max_pages_per_leaf)
