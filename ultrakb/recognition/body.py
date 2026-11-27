"""Necessary body recognition precedes optional image understanding."""

import pymupdf

from ultrakb.import_text import assess_import_text
from ultrakb.locks import LockCancelled
from ultrakb.mutation import RecoveryRequired

from .models import Asset, Evidence, RecognitionGap
from .ocr import OcrInput, OcrOutput
from .policy import digest
from .runtime import (
    RecognitionDispatchUncertain,
    RecognitionLimitReached,
    RecognitionRecoveryRequired,
)


def recognize_body(
    store,
    request_id,
    owner,
    settings,
    pages,
    evidence,
    gaps,
    ocr,
    *,
    runtime,
):
    selected, remaining, assets = list(evidence), list(gaps), []
    for page in pages:
        if (
            not page.required_body
            or page.native_reliable
            or any(e.page == page.page and e.kind != "visual_description" for e in evidence)
        ):
            continue
        pixels = store.read_input(request_id, page.image.digest, owner)
        pixmap = pymupdf.Pixmap(pixels)
        image = OcrInput(pixels, page.image.digest, pixmap.width, pixmap.height)
        from .content_cache import reuse

        cached = reuse(runtime, page, image, getattr(ocr, "profile", None))
        try:
            attempt = runtime.admit_ocr(page, image, ocr) if cached is None else None
        except RecognitionRecoveryRequired as error:
            remaining = _replace_gap(remaining, page.page, "unverified", str(error))
            continue
        except RecognitionLimitReached:
            break
        returned = False
        try:
            if cached is not None:
                result_digest, value, output = cached
            else:
                output = ocr(image, attempt)
                returned = True
                if not isinstance(output, OcrOutput) or output.profile.backend != settings.route:
                    raise ValueError("OCR returned an invalid result or a different route")
                result_digest, value = runtime.retain(page, image, output, attempt)
        except (LockCancelled, RecoveryRequired):
            raise
        except RecognitionLimitReached as error:
            if attempt is not None:
                runtime.failure(
                    attempt,
                    unknown=settings.route == "cloud_full"
                    and (returned or isinstance(error, RecognitionDispatchUncertain)),
                )
            break
        except Exception:
            if attempt is not None:
                runtime.failure(attempt, unknown=settings.route == "cloud_full")
            remaining = _replace_gap(remaining, page.page, "failed", "OCR attempt failed")
            continue
        if output.archive_status == "partial":
            remaining.append(
                RecognitionGap(
                    page=page.page,
                    kind="archive",
                    status="unverified",
                    required=False,
                    reason="Some ancillary OCR resources were not retained",
                )
            )
        assets.append(Asset.model_validate(value["raw"]))
        assets.extend(
            Asset.model_validate({key: item[key] for key in ("digest", "byte_count", "media_type")})
            for item in value["assets"]
        )
        if output.candidate_reason:
            remaining = _replace_gap(remaining, page.page, "unverified", output.candidate_reason)
            continue
        text = output.text.strip()
        usable = bool(text) and not assess_import_text(text)
        if usable and output.page_verified:
            selected.append(
                Evidence(
                    evidence_id=digest([page.page, "ocr_transcription", result_digest]),
                    page=page.page,
                    kind="ocr_transcription",
                    text=output.text,
                    text_format=output.content_format,
                    result_digest=result_digest,
                )
            )
        if usable and output.page_verified and output.body_verified and not output.structural_gaps:
            remaining = [g for g in remaining if not (g.page == page.page and g.kind == "body")]
        else:
            remaining = _replace_gap(
                remaining,
                page.page,
                "unverified",
                "OCR returned no verified body coverage; empty output is not proof of no text"
                if not usable
                else "OCR cannot verify necessary structure: " + "; ".join(output.structural_gaps),
            )
    return tuple(sorted(selected, key=lambda e: e.page)), tuple(remaining), tuple(assets)


def _replace_gap(gaps, page, status, reason):
    return [g for g in gaps if not (g.page == page and g.kind == "body")] + [
        RecognitionGap(
            page=page,
            status=status,
            required=True,
            reason=reason,
        )
    ]
