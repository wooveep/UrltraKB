"""Shared Markdown code-fence stripping helper for LLM JSON responses."""

from __future__ import annotations

import re

_FENCED_BLOCK_RE = re.compile(r"```(?:json)?\s*\n([\s\S]*?)\n```")


def strip_code_fences(text: str) -> tuple[str, bool]:
    """Strip an outer or embedded Markdown code fence, returning ``(cleaned, stripped)``."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        body = cleaned.partition("\n")[2]
        if body.rstrip().endswith("```"):
            body = body.rstrip()[:-3]
        return body.strip(), True
    match = _FENCED_BLOCK_RE.search(cleaned)
    if match:
        return match.group(1).strip(), True
    return cleaned, False


__all__ = ["strip_code_fences"]
