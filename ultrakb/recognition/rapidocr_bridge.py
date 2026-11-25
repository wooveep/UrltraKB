"""Bridge installed `rapidocr-onnxruntime` into UltraKB's PDF recognition gate."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from collections.abc import Callable
from pathlib import Path

from ultrakb.recognition.ocr import GenerationProfile, OcrAttempt, OcrInput, OcrOutput


def is_rapidocr_installed() -> bool:
    return (
        importlib.util.find_spec("rapidocr_onnxruntime") is not None
        or importlib.util.find_spec("rapidocr") is not None
    )


def _default_rapidocr_engine():
    if importlib.util.find_spec("rapidocr_onnxruntime") is not None:
        from rapidocr_onnxruntime import RapidOCR

        return RapidOCR()
    if importlib.util.find_spec("rapidocr") is not None:
        from rapidocr import RapidOCR

        return RapidOCR()
    raise RuntimeError("rapidocr-onnxruntime is not installed")


class RapidOcrRecognitionAdapter:
    """Offline CPU OCR adapter compatible with ``ultrakb.recognition.prepare_pdf``."""

    def __init__(self, *, engine_factory: Callable[[], object] | None = None) -> None:
        self._engine_factory = engine_factory or _default_rapidocr_engine
        self._engine: object | None = None
        bridge_digest = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        self.profile = GenerationProfile(
            backend="local_light",
            engine="rapidocr_onnxruntime",
            model="PP-OCRv4-onnx",
            artifacts={"application/rapidocr_bridge.py": bridge_digest},
            languages=("zh", "en"),
            profile_id="rapidocr-onnx-cpu-v1",
            parameters={"device": "CPU"},
        )

    def _get_engine(self):
        if self._engine is None:
            self._engine = self._engine_factory()
        return self._engine

    def __call__(self, image: OcrInput, attempt: OcrAttempt) -> OcrOutput:
        attempt.check_stop()
        if hashlib.sha256(image.pixels).hexdigest() != image.digest:
            raise ValueError("OCR pixels do not match their admitted input")
        engine = self._get_engine()
        result = engine(image.pixels)
        attempt.check_stop()

        entries = result[0] if isinstance(result, tuple) else getattr(result, "txts", result)
        lines: list[dict] = []
        texts: list[str] = []
        for entry in entries or ():
            if isinstance(entry, str):
                text = entry.strip()
                if text:
                    texts.append(text)
                    lines.append({"text": text})
            elif isinstance(entry, (list, tuple)) and len(entry) >= 2 and isinstance(entry[1], str):
                text = entry[1].strip()
                if not text:
                    continue
                texts.append(text)
                item: dict = {"text": text}
                if len(entry) >= 3 and isinstance(entry[2], (int, float)):
                    item["score"] = round(float(entry[2]), 4)
                lines.append(item)

        full_text = "\n".join(texts).strip()
        raw = json.dumps(
            {
                "attempt_id": attempt.attempt_id,
                "page": attempt.page,
                "input_digest": image.digest,
                "lines": lines,
                "text": full_text,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        return OcrOutput(
            text=full_text,
            raw=raw,
            lines=tuple(lines),
            body_verified=bool(full_text),
            page_verified=bool(full_text),
            profile=self.profile,
        )


__all__ = ["RapidOcrRecognitionAdapter", "is_rapidocr_installed"]
