"""Run the configured VLM parser on frozen PDF inputs through recognition."""

from __future__ import annotations

from pathlib import Path

from ultrakb.llm_execution import ModelBudgetExceeded, ModelDeadlineExceeded
from ultrakb.parsing.external_providers import VLM_OCR_POLICY, VlmOcrDispatchExpired, VlmOcrParser

from .ocr import GenerationProfile, OcrAttempt, OcrInput, OcrOutput
from .runtime import RecognitionDispatchUncertain, RecognitionLimitReached


def configured_vlm_ocr(kb_dir: Path) -> VlmOcrRecognitionAdapter | None:
    from ultrakb.config import resolve_parser_configs

    active, configs = resolve_parser_configs(kb_dir)
    if active != "vlm_ocr":
        return None
    config = configs[active]
    parser = VlmOcrParser(config=config)
    return VlmOcrRecognitionAdapter(parser) if parser.is_available(config)[0] else None


class VlmOcrRecognitionAdapter:
    def __init__(self, parser: VlmOcrParser) -> None:
        self.parser = parser
        self.profile = GenerationProfile(
            backend="cloud_full",
            engine="vlm_ocr",
            model=parser.model,
            endpoint=parser.completion_endpoint,
            parameters={"adapter": VLM_OCR_POLICY},
        )

    def __call__(self, image: OcrInput, attempt: OcrAttempt) -> OcrOutput:
        attempt.check_stop()
        try:
            response = self.parser.transcribe(
                image.pixels,
                timeout=attempt.remaining_seconds,
                max_bytes=attempt.runtime.settings.max_output_bytes,
            )
        except VlmOcrDispatchExpired as exc:
            raise RecognitionDispatchUncertain(str(exc)) from exc
        except (ModelBudgetExceeded, ModelDeadlineExceeded) as exc:
            raise RecognitionLimitReached(str(exc)) from exc
        try:
            attempt.check_stop()
        except RecognitionLimitReached as exc:
            raise RecognitionDispatchUncertain(str(exc)) from exc
        return OcrOutput(
            response.text,
            response.raw,
            self.profile,
            archive_status="complete" if response.archive_complete else "partial",
            body_verified=response.problem is None,
            content_format="markdown",
            candidate_reason=response.problem,
        )
