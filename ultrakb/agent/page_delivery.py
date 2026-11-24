"""Validate delivered page data before any publication or repair request."""

import json
import re
from collections.abc import Callable

from ultrakb.agent.page_response import PageResponseError, parse_page, parse_summary
from ultrakb.agent.page_updates import PageUpdate, UnchangedPage
from ultrakb.compilation_report import active_validation_mode, report_diagnostic
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    ValidationMode,
    ValidationSeverity,
    parse_validation_mode,
)


def validate_page_delivery(
    raw: str,
    *,
    response_protocol: str = "page-json",
    expected_sections: tuple[str, ...] = (),
    original_excerpts=None,
    page_update: PageUpdate | None = None,
    read_current: Callable[[], str] | None = None,
    proposal_only: bool = False,
    figure_context=None,
    expected_coverage: tuple[str, ...] = (),
    policy: ValidationMode | str | None = None,
) -> str | UnchangedPage:
    """Use originals to validate one response; no model calls or writes occur here."""
    mode = (
        parse_validation_mode(policy)
        if policy is not None
        else active_validation_mode(ValidationMode.LENIENT)
    )
    if response_protocol not in {
        "page-json",
        "markdown",
        "summary-json",
        "summary-page-json",
        "summary-parts-json",
    }:
        raise ValueError("Unknown page response protocol")
    if response_protocol == "summary-parts-json" and original_excerpts is None:
        raise ValueError("Structured summaries require original source windows")
    if page_update is not None and read_current is None:
        raise ValueError("A page update requires its current page reader")
    try:
        if original_excerpts is not None:
            try:
                raw = original_excerpts.response(
                    raw,
                    response_protocol,
                    expected_sections,
                    update=page_update is not None,
                    previous_description=(
                        page_update.request()["description"] if page_update is not None else None
                    ),
                    policy=mode,
                )
            except PageResponseError as error:
                if mode is ValidationMode.STRICT:
                    raise
                report_diagnostic(
                    DiagnosticItem(
                        code="excerpt_validation_bypassed",
                        severity=ValidationSeverity.SOFT_WARNING,
                        stage=(
                            PipelineStage.COMPILING_SUMMARY.value
                            if response_protocol.startswith("summary")
                            else PipelineStage.COMPILING_PAGES.value
                        ),
                        message=f"原文引文标记校验未通过（{error.code}），宽松模式自动降级继续",
                        repair_action="stripped_unresolved_excerpt_markers",
                    )
                )
                raw = re.sub(r"\[\[original:[^\]]+\]\]", "", raw)
    finally:
        # Check after proof validation, including rejection: a concurrent human
        # edit is terminal and must never consume a generated-response repair.
        if page_update is not None:
            assert read_current is not None
            current = read_current()
            page_update.require_current(current)
    if page_update is not None:
        result = page_update.apply(raw, current=current, policy=mode)
        if isinstance(result, UnchangedPage):
            return result
        if proposal_only:
            return raw
        raw = json.dumps(result, ensure_ascii=False)
    if response_protocol in {"summary-json", "summary-parts-json"}:
        decoded = parse_summary(raw, expected_sections, protocol=response_protocol, policy=mode)
        if mode is ValidationMode.LENIENT:
            if response_protocol == "summary-parts-json" and any(
                "parts" in sec for sec in decoded["sections"]
            ):
                decoded = {
                    "description": decoded["description"],
                    "sections": [
                        {
                            "id": sec["id"],
                            "content": sec.get("content")
                            or "\n\n".join(
                                p.get("text", "")
                                for p in sec.get("parts", ())
                                if isinstance(p, dict) and p.get("text")
                            )
                            or decoded["description"],
                        }
                        for sec in decoded["sections"]
                    ],
                }
            raw = json.dumps(decoded, ensure_ascii=False)
        obj = None
    elif response_protocol == "markdown":
        content, obj = raw, None
        if not content.strip():
            raise PageResponseError("page_empty_content", "The page content is empty")
    else:
        obj = parse_page(
            raw,
            strict=(mode is ValidationMode.STRICT and response_protocol == "summary-page-json"),
            policy=mode,
        )
        if mode is ValidationMode.LENIENT:
            raw = json.dumps(obj, ensure_ascii=False)
    if figure_context is not None and obj is not None:
        from ultrakb.agent.page_figures import validate_ranges

        try:
            validate_ranges(obj, figure_context.ids)
        except PageResponseError:
            if mode is ValidationMode.STRICT:
                raise
            raw_ranges = obj.get("source_ranges")
            cleaned_ranges = (
                list(
                    dict.fromkeys(
                        r for r in raw_ranges if isinstance(r, str) and r in figure_context.ids
                    )
                )
                if isinstance(raw_ranges, list)
                else []
            )
            obj = {**obj, "source_ranges": cleaned_ranges}
            raw = json.dumps(obj, ensure_ascii=False)
            report_diagnostic(
                DiagnosticItem(
                    code="figure_ranges_repaired",
                    severity=ValidationSeverity.AUTO_REPAIRED,
                    stage=PipelineStage.COMPILING_PAGES.value,
                    message="页面引用了无效的图表 source_ranges，已自动过滤为有效区间",
                    repair_action="filtered_invalid_source_ranges",
                )
            )
    if expected_coverage:
        covered = obj.get("covered_ranges") if obj else None
        valid_coverage = (
            isinstance(covered, list)
            and not any(not isinstance(v, str) for v in covered)
            and len(covered) == len(set(covered))
            and set(covered) == set(expected_coverage)
        )
        if not valid_coverage:
            if mode is ValidationMode.STRICT:
                raise PageResponseError(
                    "page_incomplete_coverage",
                    "covered_ranges must acknowledge every supplied batch range exactly once",
                )
            if obj is not None:
                obj = {**obj, "covered_ranges": list(expected_coverage)}
                raw = json.dumps(obj, ensure_ascii=False)
            report_diagnostic(
                DiagnosticItem(
                    code="coverage_ranges_repaired",
                    severity=ValidationSeverity.SOFT_WARNING,
                    stage=PipelineStage.COMPILING_PAGES.value,
                    message="批次覆盖声明 covered_ranges 不完整，宽松模式已自动补齐",
                    repair_action="filled_expected_coverage",
                )
            )
    if page_update is None and obj and obj.get("status") == "unchanged":
        if (
            mode is ValidationMode.LENIENT
            and isinstance(obj.get("content"), str)
            and obj["content"].strip()
        ):
            obj = {k: v for k, v in obj.items() if k != "status"}
            raw = json.dumps(obj, ensure_ascii=False)
        else:
            raise PageResponseError(
                "page_unchanged_not_allowed",
                "New pages and summaries require knowledge content",
            )
    return raw


def confirmed_entity_type(delivered: dict, allowed_types: frozenset[str]) -> str:
    """A proposed classification needs confirmation in validated generated content."""
    value = delivered.get("type")
    return value if value in allowed_types else "other"
