"""KB-grounded structured DOCX document generator using uploaded or built-in templates."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from ultrakb.application.query_views import QueryView, read_selected_file
from ultrakb.source_search import score_local_candidates

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_EVIDENCE_PREFIXES = ("summaries/", "concepts/", "entities/", "sources/")
_MAX_SNIPPET = 4500


def collect_kb_context(view: QueryView, intent: str, *, max_chars: int = 24000) -> str:
    """Rank bounded UTF-8 excerpts from published pages by the writing intent."""
    candidates = []
    for path in sorted(view.files):
        if (
            path != "index.md"
            and (not path.startswith(_EVIDENCE_PREFIXES) or not path.endswith(".md"))
        ) or path.startswith("sources/retained/"):
            continue
        raw = read_selected_file(view, path)
        text = raw.decode("utf-8").strip()[:_MAX_SNIPPET]
        if text:
            candidates.append({"path": path, "title": path, "text": text})
    if not candidates:
        raise ValueError("当前知识库尚无可用的知识页面，请先导入并编译文档。")

    chunks: list[str] = []
    remaining = max_chars
    for row in score_local_candidates(intent, candidates):
        candidate = row["candidate"]
        header = f"### [{candidate['path']}]\n"
        if remaining <= len(header):
            break
        body = candidate["text"][: remaining - len(header) - 1]
        block = f"{header}{body}\n"
        chunks.append(block)
        remaining -= len(block)
    return "".join(chunks)


class InvalidDocxResponse(ValueError):
    """The provider returned content that does not satisfy the Word document format."""


class _Table(BaseModel):
    model_config = ConfigDict(strict=True)
    headers: list[str] = []
    rows: list[list[str]] = []


class _Section(BaseModel):
    model_config = ConfigDict(strict=True)
    heading: str = ""
    level: int = 1
    paragraphs: list[str] = []
    bullets: list[str] = []
    table: _Table | None = None


class _Document(BaseModel):
    model_config = ConfigDict(strict=True)
    title: str = ""
    subtitle: str = ""
    placeholders: dict[str, str] = {}
    sections: list[_Section] = []


def parse_docx_response(raw_text: str) -> dict[str, Any]:
    cleaned = _FENCE_RE.sub("", raw_text.strip()).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    try:
        document = _Document.model_validate_json(cleaned)
    except ValidationError as error:
        raise InvalidDocxResponse("模型返回的 Word 文档结构不合法，请重试。") from error
    if not (document.title.strip() or document.sections or document.placeholders):
        raise InvalidDocxResponse("模型返回了空的 Word 文档，请重试。")
    return document.model_dump()


def build_prompts(
    *,
    intent: str,
    kb_context: str,
    template_meta: dict[str, Any],
    inspected: dict[str, Any],
) -> tuple[str, str]:
    placeholders = inspected.get("placeholders") or []
    headings = inspected.get("headings") or []

    template_guidance_parts = [f"模板名称：{template_meta.get('name', '默认模板')}"]
    if placeholders:
        template_guidance_parts.append(
            "模板包含以下占位符，请在 JSON 的 `placeholders` 对象中逐一给出准确填充值："
            + ", ".join(placeholders)
        )
    if headings:
        template_guidance_parts.append(
            "模板原有章节大纲如下，请尽量沿用或对应展开这些章节结构：" + " / ".join(headings[:15])
        )
    if not placeholders and not headings:
        template_guidance_parts.append(
            "模板为通用样式模板，请按专业正式文档结构组织 4-7 个清晰章节。"
        )

    system_prompt = (
        "你是 UltraKB 专业文档编撰助手。你必须严格依据提供的知识库材料，"
        "按照用户的写作意图与 Word (.docx) 模板结构，生成一份可直接交付的结构化专业文档。\n"
        "写作要求：\n"
        "1. 内容完全基于知识库真实事实，严禁编造未出现的数字、参数或结论；"
        "知识库未覆盖之处可诚实说明。\n"
        "2. 语言自然专业、逻辑清晰，不要写成“根据文档第X节提到……”的机械摘抄风格。\n"
        "3. 适当使用简洁表格（`table`）和分点列表（`bullets`）增强可读性。\n"
        "4. 仅输出合法 JSON（不要附加 Markdown 解释文字），严格符合以下 Schema：\n"
        "{\n"
        '  "title": "文档主标题",\n'
        '  "subtitle": "副标题或核心摘要（1-2句）",\n'
        '  "placeholders": {"占位符名": "填充内容"},\n'
        '  "sections": [\n'
        "    {\n"
        '      "heading": "一、章节标题",\n'
        '      "level": 1,\n'
        '      "paragraphs": ["正文段落1", "正文段落2"],\n'
        '      "bullets": ["要点1", "要点2"],\n'
        '      "table": {"headers": ["列1", "列2"], "rows": [["值1", "值2"]]}\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "（如某章节不需要表格或列表，`table` 设为 null、`bullets` 设为 []。）"
    )

    user_prompt = (
        f"## 写作意图\n{intent.strip()}\n\n"
        f"## 模板结构说明\n" + "\n".join(template_guidance_parts) + "\n\n"
        f"## 知识库参考资料\n{kb_context}\n\n"
        "请直接输出符合上述 Schema 的完整 JSON。"
    )
    return system_prompt, user_prompt
