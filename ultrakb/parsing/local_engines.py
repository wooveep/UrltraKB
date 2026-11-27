"""Optional RapidOCR parser for offline CPU OCR."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pymupdf

from ultrakb.parsing.contracts import (
    LayoutMode,
    ParsedDocument,
    ParsedPage,
    ParseOptions,
    ParserCapabilities,
    ParserConfig,
)
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationMode,
    ValidationSeverity,
)


class RapidOcrLocalParser:
    """Offline CPU Chinese/English OCR backed by RapidOCR (ONNX Runtime, Apache-2.0)."""

    capabilities = ParserCapabilities(
        provider_id="rapidocr_local",
        extensions=(".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tiff", ".bmp"),
        supports_layout_pdf=False,
        supports_ocr=True,
        requires_network=False,
        display_name="本地 RapidOCR（ONNX 离线中文 OCR）",
        priority=55,
    )

    def __init__(self, *, config: ParserConfig | None = None) -> None:
        self._config = config or ParserConfig(provider_id="rapidocr_local")

    @staticmethod
    def _find_engine_module() -> str | None:
        for mod in ("rapidocr_onnxruntime", "rapidocr"):
            if importlib.util.find_spec(mod) is not None:
                return mod
        return None

    def is_available(self, config: ParserConfig) -> tuple[bool, str | None]:
        if not config.enabled:
            return False, "provider disabled in configuration"
        try:
            from ultrakb.recognition.local import LocalOcrUnavailable, installed_profile

            installed_profile()
            return True, None
        except LocalOcrUnavailable:
            pass
        if self._find_engine_module() is None:
            return (
                False,
                "未安装本地离线 OCR，请导入 RapidOCR 离线包 (.zip) 或执行 "
                "`pip install rapidocr-onnxruntime`",
            )
        return True, None

    def _create_engine(self):
        mod_name = self._find_engine_module()
        if mod_name == "rapidocr_onnxruntime":
            from rapidocr_onnxruntime import RapidOCR

            return RapidOCR()
        if mod_name == "rapidocr":
            from rapidocr import RapidOCR

            return RapidOCR()
        raise RuntimeError("rapidocr_local unavailable")

    @staticmethod
    def _extract_lines(result) -> list[str]:
        if result is None:
            return []
        # rapidocr_onnxruntime returns (entries, elapse) where entries is [[box, text, score], ...]
        entries = result[0] if isinstance(result, tuple) else getattr(result, "txts", result)
        if not entries:
            return []
        lines: list[str] = []
        for item in entries:
            if isinstance(item, str):
                cleaned = item.strip()
            elif isinstance(item, (list, tuple)) and len(item) >= 2 and isinstance(item[1], str):
                cleaned = item[1].strip()
            else:
                cleaned = ""
            if cleaned:
                lines.append(cleaned)
        return lines

    def parse(self, source_path: Path, *, options: ParseOptions) -> ParsedDocument:
        path = Path(source_path)
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(f"Source file not found: {path}")
        ok, reason = self.is_available(self._config)
        if not ok:
            raise RuntimeError(reason or "rapidocr_local unavailable")

        engine = self._create_engine()
        ext = path.suffix.lower()
        strict = options.validation_mode is ValidationMode.STRICT
        pages: list[ParsedPage] = []
        diagnostics: list[DiagnosticItem] = []

        if ext == ".pdf":
            with pymupdf.open(str(path)) as doc:
                if doc.needs_pass:
                    raise ValueError(f"PDF is password-protected: {path.name}")
                start_page = options.page_range[0] if options.page_range else 1
                end_page = (
                    min(options.page_range[1], doc.page_count)
                    if options.page_range
                    else doc.page_count
                )
                if options.max_pages is not None:
                    end_page = min(end_page, start_page + options.max_pages - 1)
                for page_num in range(start_page, end_page + 1):
                    try:
                        page = doc[page_num - 1]
                        pix = page.get_pixmap(
                            matrix=pymupdf.Matrix(2.0, 2.0), colorspace=pymupdf.csRGB
                        )
                        lines = self._extract_lines(engine(pix.tobytes("png")))
                        text = "\n".join(lines).strip()
                        pages.append(
                            ParsedPage(
                                page_number=page_num,
                                markdown=text,
                                text=text,
                                width=float(page.rect.width),
                                height=float(page.rect.height),
                                ocr_applied=True,
                                has_images=True,
                            )
                        )
                    except Exception as exc:
                        if strict:
                            raise
                        diagnostics.append(
                            DiagnosticItem(
                                code="rapidocr_page_failed",
                                severity=ValidationSeverity.SOFT_WARNING,
                                stage=PipelineStage.PARSING.value,
                                message=f"第 {page_num} 页本地 OCR 失败，已跳过：{exc}",
                                target_path=str(path),
                                recoverable=True,
                                suggested_action=SuggestedAction.RETRY_ITEM.value,
                            )
                        )
        else:
            lines = self._extract_lines(engine(path.read_bytes()))
            text = "\n".join(lines).strip()
            pages.append(
                ParsedPage(
                    page_number=1,
                    markdown=text,
                    text=text,
                    ocr_applied=True,
                    has_images=True,
                )
            )

        markdown = "\n\n---\n\n".join(p.markdown for p in pages if p.markdown.strip())
        return ParsedDocument(
            markdown=markdown,
            pages=tuple(pages),
            assets=(),
            layout_mode=LayoutMode.FIXED_LAYOUT
            if ext == ".pdf"
            else LayoutMode.STRUCTURED_MARKDOWN,
            provider_id=self.capabilities.provider_id,
            diagnostics=tuple(diagnostics),
            metadata={"source_extension": ext, "page_count": len(pages), "ocr_engine": "rapidocr"},
        )


__all__ = ["RapidOcrLocalParser"]
