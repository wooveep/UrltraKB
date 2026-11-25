"""Body-verified native PDF outline extraction for PageIndex fast-path indexing.

Embedded PDF bookmarks are treated strictly as structural hints; extracted page
body text is always the source of truth:
- Repeated running headers/footers are filtered before heading matching.
- Every bookmark is verified against body text on its declared page (or ±1).
- If a bookmark has a stale/different title whose section number matches a
  heading in the body text, the body heading replaces the bookmark title.
- If a bookmark points to an adjacent page (±1) relative to the actual body
  heading, the page index snaps to the body page.
- Unmatched phantom bookmarks are dropped; if fewer than 70% of bookmarks match
  body text, the entire outline is rejected and PageIndex falls back to its
  body-driven LLM structure discovery.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Sequence

_SPACE_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)
_PREFIX_NUM_RE = re.compile(
    r"^(?:第?[0-9一二三四五六七八九十百千]+[章节篇部部分条款]?\s*|[0-9]+(?:\.[0-9]+)*\.?\s*)"
)
_SECTION_NUM_RE = re.compile(
    r"^(?:(?P<zh>第[0-9一二三四五六七八九十百千]+[章节篇部条款])"
    r"|(?P<num>[0-9]+(?:\.[0-9]+)*)(?=[\s、.．:：\-]|[^\d.]))"
)
_MD_HEADING_RE = re.compile(r"^#{1,6}\s+")
_TABLE_SEP_RE = re.compile(r"^[\|\-\s:]+$")
_SENTENCE_END_RE = re.compile(r"[。！？!?；;]$")


@dataclass(frozen=True)
class _TocEntry:
    level: int
    title: str
    page: int
    title_origin: str = "body_verified"
    outline_title: str | None = None


def _normalize_for_match(text: str) -> str:
    cleaned = _SPACE_RE.sub("", text.strip().lower())
    cleaned = _PUNCT_RE.sub("", cleaned)
    return cleaned


def _extract_section_number(text: str) -> str | None:
    match = _SECTION_NUM_RE.match(text.strip())
    if not match:
        return None
    raw = match.group("zh") or match.group("num")
    return raw.strip() if raw else None


def _detect_running_headers(page_texts: Sequence[str]) -> set[str]:
    """Identify repeated page headers/footers appearing across many pages."""
    num_pages = len(page_texts)
    if num_pages < 4:
        return set()
    counts: Counter[str] = Counter()
    for text in page_texts:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        edge_lines = set(lines[:2] + lines[-2:])
        for line in edge_lines:
            norm = _normalize_for_match(_MD_HEADING_RE.sub("", line))
            if norm and len(norm) <= 60:
                counts[norm] += 1
    threshold = max(3, int(num_pages * 0.25))
    return {norm for norm, count in counts.items() if count >= threshold}


def _extract_candidate_lines(page_text: str, running_headers: set[str]) -> list[str]:
    lines: list[str] = []
    for raw in page_text.splitlines():
        cleaned = _MD_HEADING_RE.sub("", raw.strip())
        cleaned = _SPACE_RE.sub(" ", cleaned).strip()
        if not cleaned or len(cleaned) > 100:
            continue
        if cleaned.isdigit() or _TABLE_SEP_RE.match(cleaned):
            continue
        if _normalize_for_match(cleaned) in running_headers:
            continue
        lines.append(cleaned)
    return lines


def _is_heading_like(line: str) -> bool:
    if len(line) > 72:
        return False
    if _SENTENCE_END_RE.search(line):
        return False
    if line.count("，") >= 2 or line.count(",") >= 3:
        return False
    return True


def _title_line_score(title: str, line: str) -> float:
    """Return match confidence in [0.0, 1.0] between a bookmark title and a body line."""
    toc_sec = _extract_section_number(title)
    line_sec = _extract_section_number(line)
    # Conflicting explicit section numbers (e.g. 11.2 vs 11.1) never match.
    if toc_sec is not None and line_sec is not None and toc_sec != line_sec:
        return 0.0

    raw_title = _normalize_for_match(title)
    raw_line = _normalize_for_match(line)
    if not raw_line:
        return 0.0
    if raw_title == raw_line:
        return 1.0

    body_title = _normalize_for_match(_PREFIX_NUM_RE.sub("", title))
    body_line = _normalize_for_match(_PREFIX_NUM_RE.sub("", line))
    if body_title and body_line and body_title == body_line:
        return 0.96

    # Containment ratio: require the shorter string to cover >= 65% of the longer.
    best = 0.0
    for left, right in ((raw_title, raw_line), (body_title, body_line)):
        if len(left) >= 3 and len(right) >= 3:
            if left in right:
                ratio = len(left) / len(right)
                if ratio >= 0.65:
                    best = max(best, 0.85 * ratio + 0.1)
            elif right in left:
                ratio = len(right) / len(left)
                if ratio >= 0.65:
                    best = max(best, 0.8 * ratio + 0.05)

    # Token overlap for spaced Latin / mixed headings (require >= 70% overlap).
    tokens = [tok for tok in re.split(r"[\s\-_/.,:;()\[\]]+", title.lower()) if len(tok) >= 3]
    if len(tokens) >= 2:
        line_lower = line.lower()
        hits = sum(1 for tok in tokens if tok in line_lower)
        overlap = hits / len(tokens)
        if overlap >= 0.7:
            best = max(best, 0.75 * overlap)

    return best


def _page_text_matches_title(title: str, page_text: str) -> bool:
    raw_norm = _normalize_for_match(title)
    stripped = _normalize_for_match(_PREFIX_NUM_RE.sub("", title))
    page_norm = _normalize_for_match(page_text)
    for cand in (stripped, raw_norm):
        if len(cand) >= 3 and cand in page_norm:
            return True
    tokens = [tok for tok in re.split(r"[\s\-_/.,:;()\[\]]+", title.lower()) if len(tok) >= 3]
    if len(tokens) >= 2:
        page_lower = page_text.lower()
        hits = sum(1 for tok in tokens if tok in page_lower)
        if (hits / len(tokens)) >= 0.7:
            return True
    return False


def _reconcile_entry_with_body(
    entry: _TocEntry,
    page_texts: Sequence[str],
    line_cache: dict[int, list[str]],
    running_headers: set[str],
) -> _TocEntry | None:
    """Verify and reconcile one bookmark entry against body text (body wins)."""
    num_pages = len(page_texts)
    candidate_pages = [
        p for p in (entry.page, entry.page - 1, entry.page + 1) if 1 <= p <= num_pages
    ]

    def _lines_for(page_no: int) -> list[str]:
        cached = line_cache.get(page_no)
        if cached is None:
            cached = _extract_candidate_lines(page_texts[page_no - 1], running_headers)
            line_cache[page_no] = cached
        return cached

    # Pass 1: Find highest-scoring heading line across declared/adjacent pages
    best_match: tuple[float, int, str] | None = None
    for page_rank, page_no in enumerate(candidate_pages):
        for line in _lines_for(page_no):
            score = _title_line_score(entry.title, line)
            if score < 0.65:
                continue
            # Slight preference for declared page over ±1 neighbor on ties
            ranked_score = score - (0.02 * page_rank)
            if best_match is None or ranked_score > best_match[0]:
                best_match = (ranked_score, page_no, line)

    if best_match is not None:
        _, matched_page, matched_line = best_match
        if _is_heading_like(matched_line):
            raw_toc = _normalize_for_match(entry.title)
            raw_line = _normalize_for_match(matched_line)
            body_toc = _normalize_for_match(_PREFIX_NUM_RE.sub("", entry.title))
            body_line = _normalize_for_match(_PREFIX_NUM_RE.sub("", matched_line))
            # Keep verified bookmark when body line is identical text (only
            # differing by detached section numbering) or a wrapped first-line prefix.
            if (body_toc and body_toc == body_line) or (
                raw_line != raw_toc and raw_line in raw_toc
            ):
                canonical = entry.title
                changed = False
            else:
                canonical = matched_line
                changed = raw_line != raw_toc
            return _TocEntry(
                level=entry.level,
                title=canonical,
                page=matched_page,
                title_origin="body_reconciled" if changed else "body_verified",
                outline_title=entry.title if changed else None,
            )
        return _TocEntry(
            level=entry.level,
            title=entry.title,
            page=matched_page,
            title_origin="body_verified",
        )

    # Pass 2: Same section number on declared/adjacent page -> adopt body heading verbatim
    toc_sec = _extract_section_number(entry.title)
    if toc_sec is not None:
        for page_no in candidate_pages:
            for line in _lines_for(page_no):
                if _extract_section_number(line) == toc_sec and _is_heading_like(line):
                    remainder = _PREFIX_NUM_RE.sub("", line).strip()
                    if remainder:
                        changed = _normalize_for_match(line) != _normalize_for_match(entry.title)
                        return _TocEntry(
                            level=entry.level,
                            title=line,
                            page=page_no,
                            title_origin="body_reconciled" if changed else "body_verified",
                            outline_title=entry.title if changed else None,
                        )

    # Pass 3: Whole-page exact/high-overlap match (handles wrapped multi-line headings)
    for page_no in candidate_pages:
        if _page_text_matches_title(entry.title, page_texts[page_no - 1]):
            return _TocEntry(
                level=entry.level,
                title=entry.title,
                page=page_no,
                title_origin="body_verified",
            )

    return None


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
                "title_origin": node.get("title_origin", "body_verified"),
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
            "title_origin": entry.title_origin,
            "nodes": [],
        }
        if entry.outline_title is not None:
            node["title_correction"] = {
                "from": entry.outline_title,
                "to": entry.title,
                "reason": "body_text_authoritative",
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
                "title_origin": "body_verified",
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
    min_match_ratio: float = 0.7,
) -> list[dict[str, Any]] | None:
    """Extract embedded PDF bookmarks and reconcile every entry against body text.

    Body text is strictly authoritative: mismatched bookmark titles are replaced
    by matching body headings, ±1 page drift snaps to the actual body page,
    unverified phantom entries are dropped, and outlines with < 70% body match
    return ``None`` so PageIndex falls back to body-driven LLM discovery.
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

    non_decreasing = sum(
        1 for i in range(1, len(entries)) if entries[i].page >= entries[i - 1].page
    )
    if non_decreasing / max(1, len(entries) - 1) < 0.9:
        return None

    monotonic: list[_TocEntry] = []
    max_seen_page = 0
    for entry in entries:
        if entry.page < max_seen_page:
            continue
        max_seen_page = entry.page
        monotonic.append(entry)

    if len(monotonic) < min_entries:
        return None

    running_headers = _detect_running_headers(page_texts)
    line_cache: dict[int, list[str]] = {}
    reconciled: list[_TocEntry] = []
    for entry in monotonic:
        verified = _reconcile_entry_with_body(entry, page_texts, line_cache, running_headers)
        if verified is not None:
            reconciled.append(verified)

    if len(reconciled) < min_entries or (len(reconciled) / len(monotonic)) < min_match_ratio:
        return None

    final_entries: list[_TocEntry] = []
    max_final_page = 0
    for item in reconciled:
        if item.page < max_final_page:
            item = _TocEntry(
                level=item.level,
                title=item.title,
                page=max_final_page,
                title_origin=item.title_origin,
                outline_title=item.outline_title,
            )
        max_final_page = item.page
        final_entries.append(item)

    if num_pages >= 4:
        if final_entries[-1].page / num_pages < min_coverage_ratio:
            return None
        if final_entries[0].page > max(10, int(num_pages * 0.35)):
            return None

    return _build_tree_from_entries(final_entries, num_pages, max_pages_per_leaf=max_pages_per_leaf)
