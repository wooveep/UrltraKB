"""One deterministic content gate shared by freezing and every consumer."""

from __future__ import annotations

import hashlib
import json

from ultrakb.parsing.contracts import LayoutMode
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationMode,
    ValidationSeverity,
    parse_validation_mode,
)


def digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def build_scan_only_diagnostic(target_path: str, classification: str) -> DiagnosticItem:
    """Construct a recoverable soft warning for scan-only/unresolved PDFs retained without OCR."""
    return DiagnosticItem(
        code="pdf_scan_only_retained",
        severity=ValidationSeverity.SOFT_WARNING,
        stage=PipelineStage.PARSING.value,
        message=(
            f"PDF 识别分类为 {classification} 且未配置 OCR，已按仅保留原件（retained_only）"
            "入库不阻断批次；可配置 OCR 解析器后补跑"
        ),
        target_path=target_path,
        repair_action="retained_only",
        recoverable=True,
        suggested_action=SuggestedAction.CONFIGURE_PARSER.value,
    )


def determine_gate(
    classification,
    evidence,
    gaps,
    *,
    validation_mode: ValidationMode | str | None = None,
):
    if classification in {"scan_only", "unresolved"} and any(
        gap.required and gap.kind == "body" and gap.status != "not_required" for gap in gaps
    ):
        if (
            validation_mode is not None
            and parse_validation_mode(validation_mode) is ValidationMode.LENIENT
        ):
            return LayoutMode.RETAINED_ONLY.value
        return "paused_required_body_gap"
    if not any(item.text.strip() for item in evidence):
        if (
            validation_mode is not None
            and parse_validation_mode(validation_mode) is ValidationMode.LENIENT
            and classification in {"scan_only", "unresolved"}
        ):
            return LayoutMode.RETAINED_ONLY.value
        return "no_usable_content"
    return "ready_with_gaps" if any(g.status != "not_required" for g in gaps) else "ready"


def project_result(result):
    from .models import DocumentProjection, FrozenRecognition

    # Revalidate even objects constructed without Pydantic validation by callers.
    frozen = FrozenRecognition.model_validate_json(result.model_dump_json())
    from .projection import page_text

    pages = tuple(
        page_text(e for e in frozen.evidence if e.page == page.page)[0] for page in frozen.pages
    )
    return DocumentProjection(
        text="\n\n".join(p for p in pages if p),
        pages=pages,
        evidence=frozen.evidence,
        gate=frozen.gate,
    )
