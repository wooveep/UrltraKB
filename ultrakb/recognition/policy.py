"""One deterministic content gate shared by freezing and every consumer."""

import hashlib
import json


def digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def determine_gate(classification, evidence, gaps):
    if classification in {"scan_only", "unresolved"} and any(
        gap.required and gap.kind == "body" and gap.status != "not_required" for gap in gaps
    ):
        return "paused_required_body_gap"
    if not any(item.text.strip() for item in evidence):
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
