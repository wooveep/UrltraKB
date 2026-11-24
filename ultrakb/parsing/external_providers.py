"""Standard HTTP adapters for optional external document parsers.

Implements :class:`MinerUApiParser`, :class:`DoclingServeParser`, and
:class:`VlmOcrParser` against configurable endpoints/API keys/timeouts with
health probing and automatic fallback to :class:`BuiltinLightParser` so no
external failure ever blocks an ingest batch.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import mimetypes
import time
from dataclasses import replace
from pathlib import Path

import httpx
import pymupdf

from ultrakb.parsing.builtin_light import BuiltinLightParser
from ultrakb.parsing.contracts import (
    ExtractedAsset,
    LayoutMode,
    ParsedDocument,
    ParsedPage,
    ParseOptions,
    ParserCapabilities,
    ParserConfig,
    ParserProviderStatus,
    ProviderHealth,
)
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationMode,
    ValidationSeverity,
)

logger = logging.getLogger(__name__)


def _normalize_base_url(endpoint: str | None) -> str | None:
    if not isinstance(endpoint, str):
        return None
    cleaned = endpoint.strip().rstrip("/")
    if not cleaned:
        return None
    if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
        return None
    return cleaned


class _HttpExternalParser:
    """Shared HTTP lifecycle, health probing, and light-fallback wrapper."""

    capabilities: ParserCapabilities
    health_paths: tuple[str, ...] = ("/health",)

    def __init__(
        self,
        *,
        config: ParserConfig | None = None,
        fallback: BuiltinLightParser | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._config = config or ParserConfig(provider_id=self.capabilities.provider_id)
        self._fallback = fallback or BuiltinLightParser()
        self._transport = transport

    def _client(self, timeout: float) -> httpx.Client:
        headers: dict[str, str] = {}
        if self._config.api_key:
            headers["Authorization"] = f"Bearer {self._config.api_key}"
        return httpx.Client(timeout=timeout, headers=headers, transport=self._transport)

    def is_available(self, config: ParserConfig) -> tuple[bool, str | None]:
        if not config.enabled:
            return False, "provider disabled in configuration"
        base = _normalize_base_url(config.endpoint)
        if base is None:
            return False, f"未配置有效的 {self.capabilities.provider_id} HTTP 端点"
        return True, None

    def probe(self, config: ParserConfig | None = None) -> ParserProviderStatus:
        """Actively probe the remote HTTP endpoint and measure latency."""
        cfg = config or self._config
        ok, reason = self.is_available(cfg)
        if not ok:
            health = ProviderHealth.DISABLED if not cfg.enabled else ProviderHealth.UNAVAILABLE
            return ParserProviderStatus(
                provider_id=self.capabilities.provider_id,
                capabilities=self.capabilities,
                available=False,
                health=health,
                reason=reason,
            )
        base = _normalize_base_url(cfg.endpoint)
        assert base is not None
        started = time.perf_counter()
        headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}
        last_error = "endpoint unreachable"
        try:
            with httpx.Client(
                timeout=min(cfg.timeout_seconds, 10.0),
                headers=headers,
                transport=self._transport,
            ) as client:
                for path in self.health_paths:
                    response = client.get(f"{base}{path}")
                    if response.status_code < 400:
                        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
                        version: str | None = None
                        try:
                            body = response.json()
                            if isinstance(body, dict) and isinstance(body.get("version"), str):
                                version = body["version"]
                        except ValueError:
                            pass
                        return ParserProviderStatus(
                            provider_id=self.capabilities.provider_id,
                            capabilities=self.capabilities,
                            available=True,
                            health=ProviderHealth.AVAILABLE,
                            version=version,
                            latency_ms=latency_ms,
                        )
                    last_error = f"HTTP {response.status_code}"
        except Exception as exc:
            last_error = str(exc)
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return ParserProviderStatus(
            provider_id=self.capabilities.provider_id,
            capabilities=self.capabilities,
            available=False,
            health=ProviderHealth.UNAVAILABLE,
            reason=last_error,
            latency_ms=latency_ms,
        )

    def _fallback_parse(
        self,
        source_path: Path,
        options: ParseOptions,
        reason: str,
    ) -> ParsedDocument:
        diag = DiagnosticItem(
            code="parser_fallback_builtin_light",
            severity=ValidationSeverity.AUTO_REPAIRED,
            stage=PipelineStage.PARSING.value,
            message=(
                f"外部解析器 {self.capabilities.provider_id} 不可用或请求失败（{reason}），"
                "已自动降级回内置轻量解析器"
            ),
            target_path=str(source_path),
            repair_action="fallback_to_builtin_light",
            recoverable=True,
            suggested_action=SuggestedAction.CONFIGURE_PARSER.value,
        )
        if self._fallback.capabilities.supports_extension(source_path.suffix):
            fallback_doc = self._fallback.parse(source_path, options=options)
            return replace(
                fallback_doc,
                diagnostics=(diag, *fallback_doc.diagnostics),
                metadata={
                    **dict(fallback_doc.metadata),
                    "fallback_from": self.capabilities.provider_id,
                    "fallback_reason": reason,
                },
            )
        return ParsedDocument(
            markdown="",
            pages=(),
            assets=(),
            layout_mode=LayoutMode.RETAINED_ONLY,
            provider_id=self._fallback.capabilities.provider_id,
            diagnostics=(diag,),
            metadata={
                "fallback_from": self.capabilities.provider_id,
                "fallback_reason": reason,
            },
        )

    def _parse_remote(
        self, source_path: Path, *, base_url: str, options: ParseOptions
    ) -> ParsedDocument:
        raise NotImplementedError

    def parse(self, source_path: Path, *, options: ParseOptions) -> ParsedDocument:
        path = Path(source_path)
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(f"Source file not found: {path}")
        ok, reason = self.is_available(self._config)
        if not ok:
            return self._fallback_parse(path, options, reason or "provider unavailable")
        base_url = _normalize_base_url(self._config.endpoint)
        assert base_url is not None
        try:
            return self._parse_remote(path, base_url=base_url, options=options)
        except Exception as exc:
            logger.warning(
                "External parser %s failed on %s: %s",
                self.capabilities.provider_id,
                path.name,
                exc,
            )
            return self._fallback_parse(path, options, str(exc))


class MinerUApiParser(_HttpExternalParser):
    """HTTP adapter for MinerU / Magic-PDF layout & formula parsing service."""

    capabilities = ParserCapabilities(
        provider_id="mineru_api",
        extensions=(".pdf", ".docx", ".pptx", ".png", ".jpg", ".jpeg"),
        supports_layout_pdf=True,
        supports_ocr=True,
        requires_network=True,
        display_name="MinerU API (复杂论文/公式/OCR)",
        priority=80,
    )
    health_paths = ("/health", "/api/v1/health")

    def _parse_remote(
        self, source_path: Path, *, base_url: str, options: ParseOptions
    ) -> ParsedDocument:
        timeout = options.timeout_seconds or self._config.timeout_seconds
        mime = mimetypes.guess_type(source_path.name)[0] or "application/octet-stream"
        with self._client(timeout) as client:
            with source_path.open("rb") as fh:
                response = client.post(
                    f"{base_url}/api/v1/parse",
                    files={"file": (source_path.name, fh, mime)},
                    data={
                        "enable_ocr": str(options.enable_ocr).lower(),
                        "preserve_layout": str(options.preserve_layout).lower(),
                    },
                )
            response.raise_for_status()
            payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("MinerU API returned a non-object JSON payload")
        markdown = str(payload.get("markdown") or payload.get("md_content") or "")
        pages: list[ParsedPage] = []
        for idx, item in enumerate(payload.get("pages") or (), start=1):
            if not isinstance(item, dict):
                continue
            page_num = int(item.get("page_number") or item.get("page") or idx)
            page_md = str(item.get("markdown") or item.get("content") or "")
            pages.append(
                ParsedPage(
                    page_number=page_num,
                    markdown=page_md,
                    text=str(item.get("text") or page_md),
                    ocr_applied=bool(item.get("ocr_applied", options.enable_ocr)),
                    has_images=bool(item.get("has_images", False)),
                )
            )
        assets: list[ExtractedAsset] = []
        for idx, asset in enumerate(payload.get("assets") or (), start=1):
            if not isinstance(asset, dict):
                continue
            raw_b64 = asset.get("base64")
            raw_bytes = base64.b64decode(raw_b64) if isinstance(raw_b64, str) else None
            assets.append(
                ExtractedAsset(
                    asset_id=str(asset.get("asset_id") or f"mineru_asset_{idx}"),
                    media_type=str(asset.get("media_type") or "image/png"),
                    filename=str(asset.get("filename") or f"mineru_asset_{idx}.png"),
                    page_number=asset.get("page_number"),
                    sha256=(
                        hashlib.sha256(raw_bytes).hexdigest()
                        if raw_bytes is not None
                        else asset.get("sha256")
                    ),
                    data=raw_bytes,
                )
            )
        return ParsedDocument(
            markdown=markdown or "\n\n---\n\n".join(p.markdown for p in pages),
            pages=tuple(pages),
            assets=tuple(assets),
            layout_mode=LayoutMode.FIXED_LAYOUT if pages else LayoutMode.STRUCTURED_MARKDOWN,
            provider_id=self.capabilities.provider_id,
            metadata={"endpoint": base_url},
        )


class DoclingServeParser(_HttpExternalParser):
    """HTTP adapter for Docling Serve (``POST /v1/convert/file``)."""

    capabilities = ParserCapabilities(
        provider_id="docling_serve",
        extensions=(".pdf", ".docx", ".pptx", ".xlsx", ".html", ".htm", ".md"),
        supports_layout_pdf=True,
        supports_ocr=True,
        requires_network=True,
        display_name="Docling Serve (IBM 结构化文档解析)",
        priority=75,
    )
    health_paths = ("/health",)

    def _parse_remote(
        self, source_path: Path, *, base_url: str, options: ParseOptions
    ) -> ParsedDocument:
        timeout = options.timeout_seconds or self._config.timeout_seconds
        mime = mimetypes.guess_type(source_path.name)[0] or "application/octet-stream"
        with self._client(timeout) as client:
            with source_path.open("rb") as fh:
                response = client.post(
                    f"{base_url}/v1/convert/file",
                    files={"files": (source_path.name, fh, mime)},
                    data={"do_ocr": str(options.enable_ocr).lower()},
                )
            response.raise_for_status()
            payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Docling Serve returned a non-object JSON payload")
        raw_doc = payload.get("document")
        doc_obj = raw_doc if isinstance(raw_doc, dict) else payload
        markdown = str(doc_obj.get("md_content") or doc_obj.get("markdown") or "")
        pages: list[ParsedPage] = []
        raw_pages = doc_obj.get("pages")
        if isinstance(raw_pages, list):
            for idx, item in enumerate(raw_pages, start=1):
                if isinstance(item, dict):
                    page_md = str(item.get("markdown") or item.get("text") or "")
                    pages.append(
                        ParsedPage(
                            page_number=int(item.get("page_number") or idx),
                            markdown=page_md,
                            text=str(item.get("text") or page_md),
                            ocr_applied=bool(options.enable_ocr),
                        )
                    )
        return ParsedDocument(
            markdown=markdown or "\n\n---\n\n".join(p.markdown for p in pages),
            pages=tuple(pages),
            assets=(),
            layout_mode=LayoutMode.FIXED_LAYOUT if pages else LayoutMode.STRUCTURED_MARKDOWN,
            provider_id=self.capabilities.provider_id,
            metadata={"endpoint": base_url},
        )


class VlmOcrParser(_HttpExternalParser):
    """OpenAI-compatible Vision-LLM OCR adapter for scanned PDFs and images."""

    capabilities = ParserCapabilities(
        provider_id="vlm_ocr",
        extensions=(".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tiff"),
        supports_layout_pdf=True,
        supports_ocr=True,
        requires_network=True,
        display_name="VLM OCR (视觉大模型扫描件识别)",
        priority=70,
    )
    health_paths = ("/v1/models", "/health")

    def _ocr_image_bytes(
        self,
        client: httpx.Client,
        base_url: str,
        image_bytes: bytes,
        media_type: str,
    ) -> str:
        model = self._config.model or "qwen-vl-ocr"
        b64 = base64.b64encode(image_bytes).decode("ascii")
        endpoint = (
            base_url
            if base_url.endswith("/chat/completions")
            else f"{base_url}/v1/chat/completions"
        )
        body = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                "Transcribe all readable text, headings, tables, and formulas "
                                "from this page into clean Markdown."
                            ),
                        },
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{media_type};base64,{b64}"},
                        },
                    ],
                }
            ],
        }
        response = client.post(endpoint, json=body)
        response.raise_for_status()
        data = response.json()
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise ValueError("VLM OCR response missing choices")
        content = choices[0].get("message", {}).get("content", "")
        if isinstance(content, list):
            return "\n".join(
                str(part.get("text", "")) for part in content if isinstance(part, dict)
            ).strip()
        return str(content).strip()

    def _parse_remote(
        self, source_path: Path, *, base_url: str, options: ParseOptions
    ) -> ParsedDocument:
        timeout = options.timeout_seconds or self._config.timeout_seconds
        ext = source_path.suffix.lower()
        strict = options.validation_mode is ValidationMode.STRICT
        pages: list[ParsedPage] = []
        diagnostics: list[DiagnosticItem] = []

        with self._client(timeout) as client:
            if ext == ".pdf":
                with pymupdf.open(str(source_path)) as doc:
                    if doc.needs_pass or doc.page_count < 1:
                        raise ValueError(f"Unreadable PDF: {source_path.name}")
                    start = options.page_range[0] if options.page_range else 1
                    end = (
                        min(options.page_range[1], doc.page_count)
                        if options.page_range
                        else doc.page_count
                    )
                    if options.max_pages is not None:
                        end = min(end, start + options.max_pages - 1)
                    succeeded_any = False
                    for page_num in range(start, end + 1):
                        try:
                            page = doc[page_num - 1]
                            pix = page.get_pixmap(dpi=150)
                            md = self._ocr_image_bytes(
                                client, base_url, pix.tobytes("png"), "image/png"
                            )
                            succeeded_any = True
                            pages.append(
                                ParsedPage(
                                    page_number=page_num,
                                    markdown=md,
                                    text=md,
                                    width=float(page.rect.width),
                                    height=float(page.rect.height),
                                    ocr_applied=True,
                                )
                            )
                        except Exception as exc:
                            if strict:
                                raise
                            diagnostics.append(
                                DiagnosticItem(
                                    code="vlm_ocr_page_failed",
                                    severity=ValidationSeverity.SOFT_WARNING,
                                    stage=PipelineStage.PARSING.value,
                                    message=f"第 {page_num} 页 VLM OCR 失败，已局部跳过：{exc}",
                                    target_path=str(source_path),
                                    recoverable=True,
                                    suggested_action=SuggestedAction.RETRY_ITEM.value,
                                )
                            )
                    if not succeeded_any:
                        raise RuntimeError("VLM OCR failed on all requested pages")
            else:
                media_type = mimetypes.guess_type(source_path.name)[0] or "image/png"
                md = self._ocr_image_bytes(client, base_url, source_path.read_bytes(), media_type)
                pages.append(ParsedPage(page_number=1, markdown=md, text=md, ocr_applied=True))

        return ParsedDocument(
            markdown="\n\n---\n\n".join(p.markdown for p in pages if p.markdown.strip()),
            pages=tuple(pages),
            assets=(),
            layout_mode=LayoutMode.FIXED_LAYOUT,
            provider_id=self.capabilities.provider_id,
            diagnostics=tuple(diagnostics),
            metadata={"endpoint": base_url, "model": self._config.model},
        )


__all__ = [
    "DoclingServeParser",
    "MinerUApiParser",
    "VlmOcrParser",
]
