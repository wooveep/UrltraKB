"""Attach independent, pinned read tools to query, chat and skill agents."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Literal

from agents import ToolOutputImage, ToolOutputText, function_tool

from ultrakb.application.query_views import (
    QuerySelection,
    QueryView,
    read_query_page,
    read_selected_file,
    selection_current,
)
from ultrakb.source_context import ANSWER_SOURCE_RULES

_VISION_MODEL_RE = re.compile(
    r"(?:"
    r"gpt-4o|gpt-4\.1|gpt-4\.5|gpt-5|gpt-4-vision|gpt-4-turbo|chatgpt-4o|"
    r"\bo3\b|\bo4-mini\b|"
    r"claude-3|claude-4|claude-(?:sonnet|opus|haiku)-4|"
    r"gemini(?!-embedding)|"
    r"qwen\d*(?:\.\d+)?-(?:vl|omni)|qvq|"
    r"glm-4(?:\.\d+)?v|"
    r"pixtral|internvl|deepseek-vl|kimi-vl|minicpm-v|step-1v|llava|"
    r"(?:^|[-_/])(?:vl|vision|multimodal)(?:$|[-_/.])"
    r")"
)
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"})


def is_vision_capable_model(model: str | None) -> bool:
    """Return True when *model* identifies a vision/multimodal-capable model."""
    if not isinstance(model, str) or not model.strip():
        return False
    normalized = model.strip().lower()
    if normalized.startswith("litellm/"):
        normalized = normalized.removeprefix("litellm/")
    if "embedding" in normalized or "tts" in normalized or "whisper" in normalized:
        return False
    return bool(_VISION_MODEL_RE.search(normalized))


def _resolve_vision_capability(
    agent: Any,
    executor: Any = None,
    *,
    vision_capable: bool | None = None,
) -> bool:
    """Determine whether the agent should receive the SHA-256-pinned ``get_image`` tool."""
    if vision_capable is not None:
        return bool(vision_capable)
    env_flag = os.environ.get("ULTRAKB_VISION_ENABLED", "").strip().lower()
    if env_flag in {"1", "true", "yes", "on"}:
        return True
    if env_flag in {"0", "false", "no", "off"}:
        return False
    settings = getattr(agent, "model_settings", None)
    extra_args = getattr(settings, "extra_args", None) if settings is not None else None
    if isinstance(extra_args, dict):
        for key in ("multimodal", "supports_vision", "vision"):
            if key in extra_args and isinstance(extra_args[key], bool):
                return extra_args[key]
    raw_model = getattr(agent, "model", None)
    model_name: str | None = None
    if isinstance(raw_model, str):
        model_name = raw_model
    elif raw_model is not None and isinstance(getattr(raw_model, "model", None), str):
        model_name = raw_model.model
    elif executor is not None:
        try:
            model_name = executor.bindings.model("answer")
        except Exception:
            model_name = None
    return is_vision_capable_model(model_name)


def _resolve_snapshot_image_path(view: QueryView, image_path: str) -> str:
    """Resolve *image_path* strictly against the pinned publication manifest."""
    cleaned = image_path.strip().replace("\\", "/")
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if (
        not cleaned
        or Path(cleaned).is_absolute()
        or any(part in {"", ".", ".."} for part in cleaned.split("/"))
    ):
        raise ValueError("Access denied: image_path must be a relative path inside the snapshot.")
    candidates = [cleaned]
    if not cleaned.startswith("sources/"):
        candidates.append(f"sources/{cleaned}")
    for candidate in candidates:
        if candidate in view.files and Path(candidate).suffix.lower() in _IMAGE_SUFFIXES:
            return candidate
    raise ValueError(f"Image not found in this reading snapshot: {image_path}")


def evidence_input(input_data):
    """Preserve conversation context; source readers remain pinned per request."""
    return input_data


def selection_catalog(selection: QuerySelection) -> str:
    lines = [*selection.missing]
    for view in selection.views:
        lines.append("Knowledge base document catalog")
        if "index.md" in view.files:
            lines.append(read_query_page(selection, "index.md", view_id=view.view_id))
        else:
            lines.extend(f"  {name}" for name in sorted(view.files) if name.endswith(".md"))
        from ultrakb.source_reading import source_capabilities

        for source in source_capabilities(view).values():
            lines.append(json.dumps(source, ensure_ascii=False))
    return "\n".join(lines) or "No permitted knowledge evidence is available."


def _selected(selection: QuerySelection) -> QueryView:
    if len(selection.views) != 1:
        raise ValueError("A reader requires one bound source collection")
    return selection.views[0]


def _read_error(context, error: Exception) -> str:
    from ultrakb.llm_execution import raise_if_terminal

    raise_if_terminal(error)
    from agents.exceptions import ModelBehaviorError

    from ultrakb.source_pages import PageRangeError
    from ultrakb.source_reading import CATALOG_ACTION, ReaderFailure

    code, message, action = (
        "invalid_arguments",
        "Use the tool's declared argument types.",
        CATALOG_ACTION,
    )
    if isinstance(error, ReaderFailure):
        code, message, action = error.code, error.message, error.action
    elif "changed after selection" in str(error):
        code, message = "stale_snapshot", "Evidence changed after selection; start a new question."
    elif "missing" in str(error).lower() or "not found" in str(error).lower():
        code, message = "content_not_found", "Document not found or image missing in this snapshot."
    elif isinstance(error, PageRangeError):
        code, message = "range_out_of_bounds", "Choose a recorded native range from index.md."
    elif not isinstance(error, (ModelBehaviorError, ValueError, TypeError)):
        code, message = "read_failed", "The source could not be read; use the catalog to recover."
    return json.dumps(
        {"status": "error", "reason_code": code, "message": message, "reading_action": action},
        ensure_ascii=False,
    )


def _original_payload(selected: dict, offset: int) -> dict:
    from ultrakb.agent.evidence_payload import project_evidence

    return {
        **project_evidence(selected, offset=offset),
        "content_kind": "original_source",
    }


def restrict_query_agent(
    agent,
    selection: QuerySelection,
    *,
    checkpoints=None,
    vision_capable: bool | None = None,
):
    """Replace every wiki reader; preserving artifact writers grants no extra knowledge reads."""
    if len(selection.views) > 1:
        raise ValueError("Multiple source collections are unsupported; bind one at the application")

    from ultrakb.context.knowledge import KnowledgeRetrieval
    from ultrakb.llm_execution import active_executor
    from ultrakb.source_reading import require_reader, source_capabilities

    sources = source_capabilities(_selected(selection)) if selection.views else {}
    available = {tool for source in sources.values() for tool in source["readers"]}
    executor = active_executor()
    allow_vision = _resolve_vision_capability(agent, executor, vision_capable=vision_capable)
    from ultrakb.image_coverage import ImageCoverage
    from ultrakb.original_context import original_context

    images = ImageCoverage(_selected(selection), executor=executor) if selection.views else None
    retrieval = KnowledgeRetrieval(selection, executor, images=images) if executor else None
    original_indexes: dict = {}

    @function_tool(failure_error_function=_read_error)
    async def search_knowledge(query: str) -> str:
        """Find relevant originals in this knowledge base and read bounded native locations.

        Use a complete question. Returned coverage is partial; follow original reading actions
        for unread material. Missing candidates do not establish that a fact does not exist.
        """
        from ultrakb.context.workers import run_blocking

        result = (
            await run_blocking(lambda: retrieval.search(query))
            if retrieval
            else {
                "status": "unavailable",
                "hits": [],
                "diagnostics": ["Use read_file(index.md) and the original readers"],
            }
        )
        return json.dumps(result, ensure_ascii=False)

    @function_tool(failure_error_function=_read_error)
    def read_file(path: str) -> str:
        """Read a permitted Markdown page in the current knowledge base.

        Use index.md for document identifiers and executable native reading actions.
        """
        if path == "index.md":
            return selection_catalog(selection)
        view = _selected(selection)
        from ultrakb.application.query_views import resolve_read_path

        path = resolve_read_path(view, path)
        return read_query_page(selection, path, view_id=view.view_id, strict=True)

    def read_pages(doc_name, pages, tool, part=None, offset=0):
        source = require_reader(sources, doc_name, tool)
        view = _selected(selection)
        from ultrakb.source_pages import read_page_selection, select_page_part
        from ultrakb.source_reading import ReaderFailure

        raw = json.loads(read_selected_file(view, source["path"]))
        selected = select_page_part(read_page_selection(raw, pages), part)
        if any(note.startswith("No recorded content") for note in selected["diagnostics"]):
            raise ReaderFailure(
                "range_out_of_bounds",
                "Requested pages are outside the recorded range.",
                source["reading_action"],
            )
        payload = _original_payload(selected, offset)
        content = view.provenance + "\n\n" + json.dumps(payload, ensure_ascii=False)
        content += "\nSource context: " + json.dumps(
            original_context(
                source, raw, {"pages": pages, **({"part": part} if part else {})}, selected=payload
            ),
            ensure_ascii=False,
        )
        if images:
            content += "\nImage coverage: " + json.dumps(
                images.listed(source, payload.get("units", [])), ensure_ascii=False
            )
        return content

    @function_tool(failure_error_function=_read_error)
    def get_page_content(doc_name: str, pages: str, offset: int = 0) -> str:
        """Read recorded physical pages, using a page range such as 1-3.

        Image references locate preserved originals for the reader; images are not interpreted.
        Use offset=0 initially, then repeat the same range with continuation.
        """
        return read_pages(doc_name, pages, "get_page_content", offset=offset)

    @function_tool(failure_error_function=_read_error)
    def get_slide_content(
        doc_name: str, slides: str, part: Literal["all", "body", "notes"], offset: int = 0
    ) -> str:
        """Read recorded slides with their complete content, visible body, or speaker notes."""
        return read_pages(
            doc_name, slides, "get_slide_content", None if part == "all" else part, offset
        )

    @function_tool(failure_error_function=_read_error)
    def get_text_content(doc_name: str, chars: str, offset: int = 0) -> str:
        """Read a frozen Unicode codepoint range START:END (0-based, end exclusive).

        Returns exact original-file locators separately from normalized text coordinates.
        Text has no physical pages. Choose doc_name from read_file(index.md); use offset=0
        initially, then the returned continuation for further reading.
        """
        import json

        from ultrakb.text_source import read_text_selection

        source = require_reader(sources, doc_name, "get_text_content")
        view = _selected(selection)
        raw = json.loads(read_selected_file(view, source["path"]))
        selected = read_text_selection(raw, chars)
        payload = _original_payload(selected, offset)
        payload["source_context"] = original_context(
            source, raw, {"chars": chars, "offset": offset}, selected=payload
        )
        return view.provenance + "\n\n" + json.dumps(payload, ensure_ascii=False)

    @function_tool(failure_error_function=_read_error)
    def get_block_content(doc_name: str, blocks: str, offset: int = 0) -> str:
        """Read frozen blocks, original ranges and display context in one allowed view.

        blocks uses one-based ordinals (e.g. 1,3-5). These are not physical pages.
        Use offset=0 initially, then the returned continuation.
        """
        import json

        from ultrakb.block_package import read_block_selection

        source = require_reader(sources, doc_name, "get_block_content")
        view = _selected(selection)
        raw = json.loads(read_selected_file(view, source["path"]))
        selected = read_block_selection(raw, blocks)
        payload = _original_payload(selected, offset)
        payload["source_context"] = original_context(
            source, raw, {"blocks": blocks, "offset": offset}, selected=payload
        )
        return view.provenance + "\n\n" + json.dumps(payload, ensure_ascii=False)

    @function_tool(failure_error_function=_read_error)
    def get_cell_content(doc_name: str, cells: str, offset: int = 0) -> str:
        """Read finite worksheet ranges in A1 notation, retaining cell locations.

        Use offset=0 initially; repeat the same range with offset=continuation.
        """
        from ultrakb.text_source import read_text_selection
        from ultrakb.workbooks.selection import select_cells

        source = require_reader(sources, doc_name, "get_cell_content")
        view = _selected(selection)
        raw = json.loads(read_selected_file(view, source["path"]))
        full = read_text_selection(raw)
        selected = select_cells(full, cells)
        payload = _original_payload(selected, offset)
        payload["source_context"] = original_context(
            source, raw, {"cells": cells, "offset": offset}, selected=payload
        )
        return view.provenance + "\n\n" + json.dumps(payload, ensure_ascii=False)

    @function_tool(failure_error_function=_read_error)
    def search_originals(terms: list[str], doc_name: str = "") -> str:
        """Locate phrases in the current sources; read the matching original next.

        Use doc_name="" to search all permitted documents, or an identifier from index.md.
        Empty results only mean this literal search found no matches.
        """
        from ultrakb.agent.evidence_search import search_originals as search

        return json.dumps(
            search(selection, terms, doc_name=doc_name, indexes=original_indexes),
            ensure_ascii=False,
        )

    @function_tool(failure_error_function=_read_error)
    def get_image(image_path: str) -> list[ToolOutputImage | ToolOutputText]:
        """Inspect a snapshot-pinned original image (chart, diagram, formula, or scan).

        image_path must be a relative path recorded in this publication snapshot
        (e.g. 'sources/images/doc/p1_img1.png' or 'images/doc/p1_img1.png').
        """
        from ultrakb.agent.tools import read_wiki_image

        view = _selected(selection)
        resolved = _resolve_snapshot_image_path(view, image_path)
        expected_digest = view.files[resolved]
        pinned_bytes = read_selected_file(view, resolved)
        encoded = read_wiki_image(
            resolved,
            str(view.scope.wiki_dir),
            expected_digest=expected_digest,
            data=pinned_bytes,
        )
        if encoded.get("type") != "image" or not encoded.get("image_url"):
            raise ValueError(encoded.get("text", "Image could not be loaded."))
        metadata: dict[str, Any] = {
            "path": resolved,
            "content_digest": expected_digest,
            "content_kind": "original_image",
        }
        if images is not None:
            matched = next(
                (occ for occ in images.occurrences.values() if occ.get("path") == resolved),
                None,
            )
            if matched is not None:
                receipt = images.receipts.prepare({**matched, "content_digest": expected_digest})
                metadata["delivery_id"] = receipt["delivery_id"]
                metadata["occurrence_id"] = matched["occurrence_id"]
        return [
            ToolOutputImage(image_url=encoded["image_url"]),
            ToolOutputText(text=json.dumps(metadata, ensure_ascii=False)),
        ]

    readers = {
        "read_file",
        "get_page_content",
        "get_slide_content",
        "get_block_content",
        "get_text_content",
        "get_image",
        "get_cell_content",
        "search_originals",
        "search_knowledge",
        "record_source_fact",
        "read_wiki_file",
        "list_wiki_dir",
        "query_wiki",
    }
    extra_tools = [tool for tool in agent.tools if getattr(tool, "name", None) not in readers]
    vision_note = (
        " Use get_image(image_path) to verify charts, diagrams, formulas or scanned pages."
        if allow_vision
        else ""
    )
    instructions = (
        "\n\n# Reading this knowledge base\n"
        "Begin ordinary knowledge questions with search_knowledge(query). It selects "
        "relevant originals and wiki pages and rereads pinned originals. "
        "If you already have a valid exact source location, read it directly. "
        "Use read_file(index.md) for the document/concept/entity index. "
        "Execute returned reading_action or continuation_action with exact arguments. "
        "Only registered tools apply to this source collection. Cite sources naturally "
        "(document title and page/section) without quoting raw internal file paths or JSON fields."
        + vision_note
        + ANSWER_SOURCE_RULES
        + "\n# End knowledge-base reading\n"
    )
    native = [
        get_page_content,
        get_slide_content,
        get_text_content,
        get_block_content,
        get_cell_content,
    ]
    selected_tools = [
        search_knowledge,
        read_file,
        *[tool for tool in native if tool.name in available],
    ]
    if sources:
        selected_tools.append(search_originals)
    if allow_vision and selection.views:
        selected_tools.append(get_image)
    if executor:
        if checkpoints is not None:
            from ultrakb.storage.read_checkpoints import checkpoint_reader

            for tool in selected_tools:
                checkpoint_reader(tool, checkpoints, executor)

        def bounded(tool):
            invoke = tool.on_invoke_tool

            async def read(context, arguments):
                from ultrakb.application.execution import activity, current_execution

                stage = (
                    "retrieving"
                    if tool.name in {"search_knowledge", "search_originals"}
                    else "reading"
                )
                with activity(stage, tool_call_id=getattr(context, "tool_call_id", None)) as data:
                    result = await invoke(context, arguments)
                    if tool.name == "get_image" and isinstance(result, list):
                        meta_text = next(
                            (
                                getattr(item, "text", "")
                                for item in result
                                if getattr(item, "type", "") == "text"
                            ),
                            "",
                        )
                        try:
                            payload = json.loads(meta_text) if meta_text else {}
                            if not isinstance(payload, dict):
                                payload = {}
                        except (ValueError, TypeError):
                            payload = {}
                        capacity_probe: Any = {"tool": "get_image", **payload}
                    else:
                        capacity_probe = result
                        try:
                            body, marker, source_context = str(result).partition(
                                "\nSource context: "
                            )
                            # Markdown is authored content, not a reader payload. Only its
                            # whole-result error envelope is JSON; never parse the body.
                            payload = json.loads(
                                str(result)
                                if tool.name == "read_file"
                                else body.split("\n\n", 1)[-1]
                            )
                            if not isinstance(payload, dict):
                                payload = {}
                            if marker and tool.name != "read_file":
                                payload["source_context"] = json.loads(
                                    source_context.split("\nImage coverage:", 1)[0]
                                )
                        except (ValueError, TypeError):
                            payload = {}
                    if payload.get("status") == "error":
                        data["status"] = "failed"
                        data["reason_code"] = payload.get("reason_code", "read_failed")
                    min_tokens = (
                        1024 if tool.name == "get_image" and isinstance(result, list) else 0
                    )
                    if not executor.reserve_tool_output(capacity_probe, minimum_tokens=min_tokens):
                        from ultrakb.source_reading import ReaderFailure

                        data["status"] = "failed"
                        data["reason_code"] = "context_capacity"
                        return _read_error(
                            context,
                            ReaderFailure(
                                "context_capacity",
                                "Reader result exceeds the remaining context; "
                                "request a narrower native range.",
                            ),
                        )
                    if execution := current_execution():
                        if tool.name == "read_file" and payload.get("status") != "error":
                            path = json.loads(arguments).get("path", "")
                            if path.startswith("sources/"):
                                from ultrakb.application.query_views import resolve_read_path

                                path = resolve_read_path(_selected(selection), path)
                                payload = {
                                    "content": result,
                                    "content_kind": "original_source",
                                    "content_digest": _selected(selection).files[path],
                                    "path": path,
                                }
                        execution.record_reads(payload)
                    return result

            tool.on_invoke_tool = read

        for tool in selected_tools:
            bounded(tool)
    base_instructions, marker, previous = (agent.instructions or "").partition(
        "\n\n# Reading this knowledge base"
    )
    if marker:
        base_instructions += previous.partition("\n# End knowledge-base reading\n")[2]
    return agent.clone(
        tools=[*selected_tools, *extra_tools], instructions=base_instructions + instructions
    )


def evidence_answer(answer: str, selection: QuerySelection) -> str:
    """Keep the generated answer; source metadata does not rewrite its claims."""
    if not selection.has_evidence:
        return "知识库中没有可读取的原文，请先导入资料。"
    if not selection_current(selection):
        return answer.rstrip() + "\n\n回答期间资料发生变更，请重新提问以读取当前内容。"
    return answer
