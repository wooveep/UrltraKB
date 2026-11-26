"""Answer voice/style presets, lean Q&A schema, and safe answer generation params."""

from __future__ import annotations

import re
from typing import Any, Literal

AnswerStyle = Literal["natural", "concise", "audit"]
AnswerReasoningEffort = Literal["default", "none", "low", "medium", "high"]

DEFAULT_ANSWER_STYLE: AnswerStyle = "natural"
VALID_ANSWER_STYLES: frozenset[str] = frozenset({"natural", "concise", "audit"})
VALID_ANSWER_REASONING_EFFORTS: frozenset[str] = frozenset(
    {"default", "none", "low", "medium", "high"}
)

# Reasoning-only models whose upstream APIs reject or ignore explicit `temperature`.
_NO_TEMPERATURE_MODEL_RE = re.compile(
    r"(?:^|/)(?:o1|o3|o4-mini|deepseek-reasoner|gpt-5(?:\.\d+)?(?:$|[-_]))",
    re.IGNORECASE,
)

# Lean wiki overview for Q&A agents (omits compiler/OKF frontmatter & log rules).
QUERY_SCHEMA_MD = """\
# Knowledge Base Layout
- `index.md` — Catalog of documents, concepts, entities, and explorations.
- `summaries/` — Per-document summaries linking to original sources.
- `concepts/` & `entities/` — Cross-document topic and entity syntheses.
- `sources/` — Preserved original documents and extracted figures (read-only).
- `explorations/` — Saved analyses and chat-derived notes.
"""

_STYLE_GUIDANCE: dict[AnswerStyle, str] = {
    "natural": (
        "## Response Style (Natural Advisor)\n"
        "- Answer the user's question directly like a knowledgeable domain advisor: make the "
        "subject itself the main topic (e.g. architecture, workflow, recommendations), not a "
        "meta-report about what files exist in the knowledge base.\n"
        "- Start with a clear direct conclusion, then organize explanations, comparisons, or "
        "practical steps in smooth, readable Markdown. Cite page or section numbers lightly "
        "inline (e.g. `（P20）` or `(p. 20)`) instead of dumping internal filenames like "
        "`sources/*.json`.\n"
        "- Keep facts strictly grounded in the originals you read, but internalize verification "
        "discipline: never expose internal tool names, JSON fields (such as `not_attempted`), "
        "or boilerplate headings like '局部缺口' / '推导说明（标注为推断，非原文）'.\n"
        "- If key requested details are not covered by the materials, note it briefly and "
        "naturally in one sentence. Mention unread charts/figures only when the question "
        "actually depends on a figure."
    ),
    "concise": (
        "## Response Style (Concise Direct)\n"
        "- Deliver the core answer immediately in 1–3 compact paragraphs or tight bullet points.\n"
        "- Include exact figures, parameters, conditions, and light inline page citations "
        "without background padding, meta-commentary about document structure, or internal "
        "file/status terms.\n"
        "- If a requested detail is missing from the sources, add at most one short closing "
        "sentence."
    ),
    "audit": (
        "## Response Style (Strict Audit)\n"
        "- Produce a high-rigor evidence-verified answer suitable for technical/compliance "
        "review.\n"
        "- Bind each factual claim to its exact subject, condition, section/page location, and "
        "normative strength (mandatory requirement vs optional capability vs recommendation).\n"
        "- Explicitly separate direct source facts from derived reasoning, and clearly state "
        "coverage boundaries or unread figures where relevant, while still keeping internal JSON "
        "status codes human-readable."
    ),
}

_ZH_VOICE_GUIDANCE: dict[AnswerStyle, str] = {
    "natural": (
        "请用自然、流畅、专业的技术顾问口吻直接回答中文问题："
        "以业务/技术对象本身为主语展开说明，不要以“根据当前知识库唯一文档…”开头，"
        "不要罗列内部文件路径或英文状态码，也不要堆砌固定免责小节。"
    ),
    "concise": ("请用极简、直截了当的中文给出结论与核心要点，去掉铺垫和套话，只在必要处轻标页码。"),
    "audit": (
        "请用严谨清晰的中文逐条给出依据、适用条件、规范强度与信息边界，区分原文事实与推导判断。"
    ),
}


def normalize_answer_style(value: Any) -> AnswerStyle:
    """Return a validated answer style, defaulting to ``'natural'``."""
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned in VALID_ANSWER_STYLES:
            return cleaned  # type: ignore[return-value]
    return DEFAULT_ANSWER_STYLE


def format_answer_style_instructions(style: Any, language: str = "en") -> str:
    """Build style instructions localized cleanly for Chinese or other languages."""
    resolved = normalize_answer_style(style)
    block = _STYLE_GUIDANCE[resolved]
    if isinstance(language, str) and language.strip().lower().startswith("zh"):
        block = f"{block}\n- {_ZH_VOICE_GUIDANCE[resolved]}"
    return block


def supports_explicit_temperature(model: str | None) -> bool:
    """Return False for reasoning-only models known to reject explicit ``temperature``."""
    if not isinstance(model, str) or not model.strip():
        return True
    cleaned = model.strip().removeprefix("litellm/")
    return not bool(_NO_TEMPERATURE_MODEL_RE.search(cleaned))


def merge_answer_role_generation(config: dict[str, Any]) -> dict[str, dict[str, Any]] | None:
    """Merge ``answer_temperature`` / ``answer_reasoning_effort`` into ``role_generation``.

    Explicit ``role_generation['answer']`` entries always take precedence, and
    returns ``None`` / untouched mapping when neither option is configured so
    default callers emit zero extra provider parameters.
    """
    raw_gen = config.get("role_generation")
    temp = config.get("answer_temperature")
    effort = config.get("answer_reasoning_effort")
    apply_temp = (
        isinstance(temp, (int, float))
        and not isinstance(temp, bool)
        and supports_explicit_temperature(config.get("model"))
    )
    apply_effort = isinstance(effort, str) and effort in ("none", "low", "medium", "high")
    if not apply_temp and not apply_effort:
        return raw_gen
    merged: dict[str, dict[str, Any]] = (
        {role: dict(opts) for role, opts in raw_gen.items()} if isinstance(raw_gen, dict) else {}
    )
    answer_opts = dict(merged.get("answer") or {})
    if apply_temp and isinstance(temp, (int, float)) and "temperature" not in answer_opts:
        answer_opts["temperature"] = float(temp)
    if apply_effort and "reasoning_effort" not in answer_opts:
        answer_opts["reasoning_effort"] = effort
    if answer_opts:
        merged["answer"] = answer_opts
    return merged or None
