"""Heading-aware logical Markdown chunking shared by built-in parsers."""

from __future__ import annotations

import re

from ultrakb.parsing.contracts import ParsedPage

_HEADING_1_2_RE = re.compile(r"^(#{1,2})\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")

LONG_MARKDOWN_CHUNK_THRESHOLD = 4000
LOGICAL_CHUNK_MIN_CHARS = 2500
LOGICAL_CHUNK_MAX_CHARS = 4000


def _split_markdown_blocks(markdown: str) -> list[tuple[bool, str, str]]:
    """Split Markdown into ``(is_h1_or_h2, heading_text, block_text)`` preserving code fences."""
    blocks: list[tuple[bool, str, str]] = []
    buf: list[str] = []
    fence_char = ""

    def _flush() -> None:
        if buf:
            text = "\n".join(buf).strip()
            buf.clear()
            if text:
                blocks.append((False, "", text))

    for line in markdown.splitlines():
        if fence_match := _FENCE_RE.match(line):
            marker = fence_match.group(1)[0]
            fence_char = "" if fence_char == marker else (fence_char or marker)
            buf.append(line)
            continue
        if not fence_char:
            if heading_match := _HEADING_1_2_RE.match(line):
                _flush()
                blocks.append((True, heading_match.group(2).strip(), line.strip()))
                continue
            if not line.strip():
                _flush()
                continue
        buf.append(line)
    _flush()
    return blocks


def _split_oversized_block(text: str, max_chars: int) -> list[str]:
    """Break a single block exceeding *max_chars* along line boundaries."""
    if len(text) <= max_chars:
        return [text]
    pieces: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in text.splitlines():
        if len(line) > max_chars:
            if current:
                pieces.append("\n".join(current).strip())
                current, current_len = [], 0
            pieces.extend(
                seg
                for start in range(0, len(line), max_chars)
                if (seg := line[start : start + max_chars].strip())
            )
            continue
        added = len(line) + (1 if current else 0)
        if current and current_len + added > max_chars:
            pieces.append("\n".join(current).strip())
            current, current_len = [line], len(line)
        else:
            current.append(line)
            current_len += added
    if current:
        pieces.append("\n".join(current).strip())
    return [piece for piece in pieces if piece]


def chunk_long_markdown(
    markdown: str,
    *,
    threshold: int = LONG_MARKDOWN_CHUNK_THRESHOLD,
    target_min: int = LOGICAL_CHUNK_MIN_CHARS,
    target_max: int = LOGICAL_CHUNK_MAX_CHARS,
) -> list[tuple[str, str]]:
    """Split long Markdown (> *threshold* chars) into ``(heading, chunk_content)`` segments."""
    stripped = markdown.strip()
    if len(stripped) <= threshold:
        return []
    chunks: list[tuple[str, str]] = []
    parts: list[str] = []
    length = 0
    active_heading = chunk_heading = ""

    def _emit() -> None:
        nonlocal length, chunk_heading
        if parts and (body := "\n\n".join(parts).strip()):
            chunks.append((chunk_heading or active_heading or f"Section {len(chunks) + 1}", body))
        parts.clear()
        length = 0
        chunk_heading = ""

    for is_heading, heading_text, block_text in _split_markdown_blocks(stripped):
        if is_heading:
            if parts and (length >= target_min or length + len(block_text) + 2 > target_max):
                _emit()
            active_heading = heading_text
            chunk_heading = chunk_heading or heading_text
            parts.append(block_text)
            length += len(block_text) + (2 if len(parts) > 1 else 0)
            continue
        for piece in _split_oversized_block(block_text, target_max):
            added = len(piece) + (2 if parts else 0)
            if parts and length + added > target_max:
                _emit()
            chunk_heading = chunk_heading or active_heading
            parts.append(piece)
            length += len(piece) + (2 if len(parts) > 1 else 0)
    _emit()
    return chunks


def build_logical_pages(
    markdown: str,
    *,
    threshold: int = LONG_MARKDOWN_CHUNK_THRESHOLD,
    target_min: int = LOGICAL_CHUNK_MIN_CHARS,
    target_max: int = LOGICAL_CHUNK_MAX_CHARS,
) -> tuple[tuple[ParsedPage, ...], tuple[str, ...]]:
    """Convert long Markdown into consecutive 1-based logical ``ParsedPage`` objects and titles."""
    chunks = chunk_long_markdown(
        markdown, threshold=threshold, target_min=target_min, target_max=target_max
    )
    if not chunks:
        return (), ()
    pages = tuple(
        ParsedPage(page_number=idx, markdown=body, text=body, has_images="![" in body)
        for idx, (_title, body) in enumerate(chunks, start=1)
    )
    return pages, tuple(title for title, _body in chunks)


__all__ = [
    "LOGICAL_CHUNK_MAX_CHARS",
    "LOGICAL_CHUNK_MIN_CHARS",
    "LONG_MARKDOWN_CHUNK_THRESHOLD",
    "build_logical_pages",
    "chunk_long_markdown",
]
