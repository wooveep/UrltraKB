"""Deterministic post-parse Markdown cleaning pipeline.

Removes repetitive PDF headers/footers/page numbers, compresses TOC dot leaders,
and merges CJK/Latin hard-wrapped prose lines while strictly preserving headings,
lists, blockquotes, fenced code blocks, HTML/Markdown tables, and image anchors.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from ultrakb.parsing.contracts import ParsedDocument
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationSeverity,
)

_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff\u00ad]")
_DIGITS_RE = re.compile(r"\d+")
_TOC_DOTS_RE = re.compile(r"(?:\.{4,}|…{2,}|·{4,}|。{4,}|-{6,})")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+")
_LIST_RE = re.compile(
    r"^\s*(?:[-*+•●▪]\s+|\d+[.)、]\s+|[（(]?\d+[）)]\s+|[一二三四五六七八九十]+[、.．]\s+)"
)
_BLOCKQUOTE_RE = re.compile(r"^\s*>")
_IMAGE_RE = re.compile(r"^\s*!\[[^\]]*\]\([^)]+\)\s*$")
_HR_RE = re.compile(r"^\s*(?:---+|___+|\*\*\*+)\s*$")
_HTML_TABLE_OPEN_RE = re.compile(r"<table\b", re.IGNORECASE)
_HTML_TABLE_CLOSE_RE = re.compile(r"</table>", re.IGNORECASE)
_MD_TABLE_RE = re.compile(r"^\s*\|.*\|\s*$")
_SENTENCE_END_CHARS = frozenset(".!?。！？：:;；…\"'”’）】》」』")
_PAGE_NUMBER_ONLY_RE = re.compile(
    r"^(?:第\s*\d+\s*页(?:\s*/\s*共\s*\d+\s*页)?|page\s*\d+(?:\s*of\s*\d+)?|\d+\s*/\s*\d+|-\s*\d+\s*-)$",
    re.IGNORECASE,
)
_STANDALONE_SECTION_HEADING_RE = re.compile(
    r"^(?:摘\s*要|关键词|关键字|目\s*录|前\s*言|引\s*言|绪\s*论|结\s*论|结\s*语|致\s*谢|参考文献|附\s*录|"
    r"abstract|keywords?|contents|introduction|conclusion|references|acknowledgements?|"
    r"第[一二三四五六七八九十百0-9]+[章节部分篇].{0,40}|"
    r"\d+(?:\.\d+){0,3}\s+\S.{0,40})$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class CleaningStats:
    chars_before: int = 0
    chars_after: int = 0
    headers_footers_removed: int = 0
    toc_dots_compressed: int = 0
    soft_wraps_merged: int = 0

    def to_dict(self) -> dict[str, int]:
        return asdict(self)


def _is_cjk(ch: str) -> bool:
    code = ord(ch)
    return (
        0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0x3000 <= code <= 0x303F
        or 0xFF00 <= code <= 0xFFEF
    )


def _normalize_hf_key(line: str) -> str:
    """Normalize digits so running page headers/footers match across pages."""
    compact = " ".join(line.strip().split())
    return _DIGITS_RE.sub("#", compact).lower()


def _is_structural_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return True
    return bool(
        _HEADING_RE.match(s)
        or _LIST_RE.match(s)
        or _BLOCKQUOTE_RE.match(s)
        or _IMAGE_RE.match(s)
        or _HR_RE.match(s)
        or _MD_TABLE_RE.match(s)
        or s.startswith("<")
    )


def _detect_repeated_headers_footers(pages: list[str]) -> set[str]:
    """Identify normalized lines repeated in the top/bottom 4 lines across >=45% of pages."""
    if len(pages) < 3:
        return set()
    edge_counts: Counter[str] = Counter()
    for page in pages:
        non_empty = [ln.strip() for ln in page.splitlines() if ln.strip()]
        if not non_empty:
            continue
        edge_lines = non_empty[:4] + non_empty[-4:]
        seen_on_page: set[str] = set()
        for ln in edge_lines:
            if len(ln) > 120 or _is_structural_line(ln):
                continue
            key = _normalize_hf_key(ln)
            if key and key not in seen_on_page:
                seen_on_page.add(key)
                edge_counts[key] += 1

    threshold = max(3, int(len(pages) * 0.45))
    return {key for key, count in edge_counts.items() if count >= threshold}


def _should_merge_prose_lines(prev: str, curr: str) -> bool:
    if _is_structural_line(prev) or _is_structural_line(curr):
        return False
    prev_s = prev.rstrip()
    curr_s = curr.lstrip()
    if not prev_s or not curr_s:
        return False
    if prev_s[-1] in _SENTENCE_END_CHARS:
        return False
    # Never glue standalone section headings (e.g., "摘要", "Abstract", "第1章 ...", "1.1 ...")
    if _STANDALONE_SECTION_HEADING_RE.match(prev_s) or _STANDALONE_SECTION_HEADING_RE.match(curr_s):
        return False
    # Preserve short title-like / label lines (e.g., "日期：2024-12-26" or short isolated captions)
    if len(prev_s) < 18 and not _is_cjk(prev_s[-1]):
        return False
    if len(prev_s) < 12:
        return False
    # Preserve explicit key-value lines ("参数名：值" / "Key: Value")
    if "：" in curr_s[:16] or ": " in curr_s[:20]:
        return False
    # Preserve TOC lines with trailing page numbers
    if re.search(r"\s\d{1,4}$", prev_s) and len(prev_s) < 80:
        return False
    return True


def _join_prose(prev: str, curr: str) -> str:
    prev_s = prev.rstrip()
    curr_s = curr.lstrip()
    if prev_s.endswith("-") and len(prev_s) >= 2 and prev_s[-2].isascii() and curr_s[0].isascii():
        return prev_s[:-1] + curr_s
    if _is_cjk(prev_s[-1]) or _is_cjk(curr_s[0]):
        return prev_s + curr_s
    return f"{prev_s} {curr_s}"


def clean_markdown_text(
    text: str,
    *,
    repeated_hf_keys: set[str] | None = None,
    strip_edge_hf: bool = False,
) -> tuple[str, CleaningStats]:
    """Clean one page or single-document Markdown string deterministically."""
    chars_before = len(text)
    if not text:
        return "", CleaningStats()

    normalized = _ZERO_WIDTH_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = normalized.split("\n")

    headers_removed = 0
    if strip_edge_hf and repeated_hf_keys is not None:
        non_empty_indices = [idx for idx, ln in enumerate(raw_lines) if ln.strip()]
        edge_indices = set(non_empty_indices[:4] + non_empty_indices[-4:])
        filtered: list[str] = []
        for idx, ln in enumerate(raw_lines):
            stripped = ln.strip()
            if idx in edge_indices and stripped and not _is_structural_line(stripped):
                if _normalize_hf_key(stripped) in repeated_hf_keys or _PAGE_NUMBER_ONLY_RE.match(
                    stripped
                ):
                    headers_removed += 1
                    continue
            filtered.append(ln)
        raw_lines = filtered

    out_lines: list[str] = []
    fence_char = ""
    in_html_table = False
    toc_dots_compressed = 0
    soft_wraps_merged = 0

    for line in raw_lines:
        if fence_match := _FENCE_RE.match(line):
            marker = fence_match.group(1)[0]
            fence_char = "" if fence_char == marker else (fence_char or marker)
            out_lines.append(line)
            continue
        if fence_char:
            out_lines.append(line)
            continue
        if _HTML_TABLE_OPEN_RE.search(line):
            in_html_table = True
        if in_html_table:
            out_lines.append(line)
            if _HTML_TABLE_CLOSE_RE.search(line):
                in_html_table = False
            continue

        # Compress TOC dot leaders (e.g., "5.1 业务配置.............. 23" -> "5.1 业务配置 — 23")
        compressed, n_sub = _TOC_DOTS_RE.subn(" — ", line)
        if n_sub:
            toc_dots_compressed += n_sub
            line = re.sub(r"\s*—\s*", " — ", compressed).strip()

        if not line.strip():
            if out_lines and out_lines[-1] != "":
                out_lines.append("")
            continue

        if out_lines and out_lines[-1] != "" and _should_merge_prose_lines(out_lines[-1], line):
            out_lines[-1] = _join_prose(out_lines[-1], line)
            soft_wraps_merged += 1
        else:
            out_lines.append(line.rstrip())

    result = "\n".join(out_lines).strip()
    stats = CleaningStats(
        chars_before=chars_before,
        chars_after=len(result),
        headers_footers_removed=headers_removed,
        toc_dots_compressed=toc_dots_compressed,
        soft_wraps_merged=soft_wraps_merged,
    )
    return result, stats


def clean_pages_markdown(pages: list[str]) -> tuple[list[str], CleaningStats]:
    """Clean multi-page Markdown, stripping cross-page repeated headers/footers first."""
    repeated_hf = _detect_repeated_headers_footers(pages)
    cleaned_pages: list[str] = []
    before = after = hf = dots = wraps = 0
    for page in pages:
        cleaned, st = clean_markdown_text(
            page,
            repeated_hf_keys=repeated_hf,
            strip_edge_hf=len(pages) >= 3,
        )
        cleaned_pages.append(cleaned)
        before += st.chars_before
        after += st.chars_after
        hf += st.headers_footers_removed
        dots += st.toc_dots_compressed
        wraps += st.soft_wraps_merged
    return cleaned_pages, CleaningStats(before, after, hf, dots, wraps)


def clean_parsed_document(
    doc: ParsedDocument,
    *,
    target_path: Path | None = None,
) -> ParsedDocument:
    """Apply unified post-parse cleaning to a ``ParsedDocument`` while preserving page anchors."""
    if not doc.markdown and not doc.pages:
        return doc

    if doc.pages:
        cleaned_md_pages, stats = clean_pages_markdown([p.markdown for p in doc.pages])
        cleaned_text_pages, _ = clean_pages_markdown([p.text for p in doc.pages])
        next_pages = tuple(
            replace(page, markdown=md_p, text=txt_p)
            for page, md_p, txt_p in zip(
                doc.pages, cleaned_md_pages, cleaned_text_pages, strict=True
            )
        )
        next_markdown = "\n\n---\n\n".join(p.markdown for p in next_pages if p.markdown.strip())
    else:
        next_markdown, stats = clean_markdown_text(doc.markdown)
        next_pages = ()

    next_meta = {**dict(doc.metadata), "cleaning": stats.to_dict()}
    diagnostics = list(doc.diagnostics)
    if (
        stats.headers_footers_removed > 0
        or stats.toc_dots_compressed >= 5
        or stats.soft_wraps_merged >= 5
    ):
        parts = []
        if stats.headers_footers_removed:
            parts.append(f"去重页眉/页脚 {stats.headers_footers_removed} 处")
        if stats.toc_dots_compressed:
            parts.append(f"压缩目录引导点 {stats.toc_dots_compressed} 处")
        if stats.soft_wraps_merged:
            parts.append(f"合并软换行 {stats.soft_wraps_merged} 处")
        diagnostics.append(
            DiagnosticItem(
                code="document_cleaned_noise",
                severity=ValidationSeverity.AUTO_REPAIRED,
                stage=PipelineStage.PARSING.value,
                message="解析后自动清洗完成：" + "、".join(parts),
                target_path=str(target_path) if target_path else None,
                repair_action="post_parse_cleaning",
                recoverable=False,
                suggested_action=SuggestedAction.NONE.value,
            )
        )

    return replace(
        doc,
        markdown=next_markdown,
        pages=next_pages,
        diagnostics=tuple(diagnostics),
        metadata=next_meta,
    )


__all__ = [
    "CleaningStats",
    "clean_markdown_text",
    "clean_pages_markdown",
    "clean_parsed_document",
]
