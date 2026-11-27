"""Transcribe only isolated image pixels before independently describing them."""

import pymupdf

from ultrakb.import_text import assess_import_text
from ultrakb.locks import LockCancelled
from ultrakb.mutation import RecoveryRequired

from .models import Evidence, RecognitionGap
from .ocr import OcrInput
from .policy import digest
from .runtime import (
    RecognitionDispatchUncertain,
    RecognitionLimitReached,
    RecognitionRecoveryRequired,
)


def recognize_image_text(store, request_id, owner, runtime, figures, evidence, gaps, ocr):
    completed, selected, remaining = [], list(evidence), list(gaps)
    for figure in figures:
        region = f"figure:{figure.ordinal}"
        body = [
            e
            for e in evidence
            if e.page == figure.page and e.region == "page" and e.kind != "visual_description"
        ]
        if figure.entire_body and body:
            figure = figure.model_copy(update={"has_text_candidate": True})
        if (
            figure.entire_body
            and body
            and not any(
                g.page == figure.page and g.region == "page" and g.kind == "body" and g.required
                for g in gaps
            )
        ):
            # This containment is specific to this original page. It does not
            # register page OCR as a reusable independent-image content result.
            figure = figure.model_copy(
                update={
                    "transcription": "\n\n".join(e.text for e in body),
                    "transcription_result": body[0].result_digest,
                }
            )
            remaining = [
                g
                for g in remaining
                if not (g.page == figure.page and g.region == region and g.kind == "body")
            ]
            completed.append(figure)
            continue
        attempt = None
        returned = False
        try:
            runtime.check()
            pixels = store.read_input(request_id, figure.image.digest, owner)
            pixmap = pymupdf.Pixmap(pixels)
            image = OcrInput(pixels, figure.image.digest, pixmap.width, pixmap.height, "image")
            from .content_cache import reuse

            cached = reuse(runtime, figure, image, getattr(ocr, "profile", None), region=region)
            if cached is not None:
                result, _, output = cached
            else:
                attempt = runtime.admit_ocr(figure, image, ocr, region=region)
                output = ocr(image, attempt)
                returned = True
                result, _ = runtime.retain(figure, image, output, attempt)
            if output.page_verified and output.text.strip():
                figure = figure.model_copy(update={"has_text_candidate": True})
            if (
                output.page_verified
                and output.body_verified
                and not output.structural_gaps
                and output.text.strip()
                and not assess_import_text(output.text)
            ):
                remaining = [
                    g
                    for g in remaining
                    if not (g.page == figure.page and g.region == region and g.kind == "body")
                ]
                figure = figure.model_copy(
                    update={"transcription": output.text, "transcription_result": result}
                )
                selected.append(
                    Evidence(
                        evidence_id=digest([figure.page, region, result]),
                        page=figure.page,
                        region=region,
                        kind="ocr_transcription",
                        text=output.text,
                        result_digest=result,
                        precision="region" if figure.bbox else "page",
                        bbox=figure.bbox,
                    )
                )
            else:
                remaining.append(
                    RecognitionGap(
                        page=figure.page,
                        region=region,
                        status="unverified",
                        required=True,
                        reason=output.candidate_reason or "Image-internal text remains unverified",
                    )
                )
        except (LockCancelled, RecoveryRequired):
            raise
        except Exception as error:
            if attempt is not None:
                runtime.failure(
                    attempt,
                    unknown=runtime.settings.route == "cloud_full"
                    and (
                        returned
                        or isinstance(error, RecognitionDispatchUncertain)
                        or not isinstance(error, RecognitionLimitReached)
                    ),
                )
            remaining.append(
                RecognitionGap(
                    page=figure.page,
                    region=region,
                    status="unverified",
                    required=True,
                    reason=(
                        str(error)
                        if isinstance(error, RecognitionRecoveryRequired)
                        else "Image-internal OCR did not complete"
                    ),
                )
            )
            if isinstance(error, RecognitionLimitReached):
                completed.append(figure)
                completed.extend(figures[len(completed) :])
                break
        completed.append(figure)
    return tuple(completed), tuple(selected), tuple(remaining)
