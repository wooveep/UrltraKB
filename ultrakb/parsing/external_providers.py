"""HTTP document parser for OpenAI-compatible vision OCR."""

from __future__ import annotations

import base64
import json
import logging
import mimetypes
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pymupdf

from ultrakb.llm_execution import ModelDeadlineExceeded
from ultrakb.parsing.contracts import (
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
VLM_OCR_POLICY = "vlm-ocr-image-v2"
VLM_NEEDS_KEY_CONFIRMATION = "credential_needs_confirmation"
_MAX_RESPONSE_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class VlmOcrResponse:
    text: str
    raw: bytes = field(repr=False)
    finish_reason: str | None = None
    problem: str | None = None
    archive_complete: bool = True

    def verified_text(self) -> str:
        if self.problem:
            raise ValueError(self.problem)
        return self.text


class VlmOcrDispatchExpired(ModelDeadlineExceeded):
    """The model execution deadline expired after the response arrived."""


def _normalize_base_url(endpoint: str | None) -> str | None:
    if not isinstance(endpoint, str):
        return None
    cleaned = endpoint.strip().rstrip("/")
    if not cleaned:
        return None
    try:
        url = urlsplit(cleaned)
        url.port  # Validate the port before using this as a credential destination.
    except ValueError:
        return None
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.username is not None
        or "?" in cleaned
        or "#" in cleaned
    ):
        return None
    return cleaned


def vlm_completion_url(endpoint: str | None) -> str | None:
    """Resolve the actual request URL and normalize it like the HTTP transport."""
    base = _normalize_base_url(endpoint)
    if base is None:
        return None
    if not base.endswith("/chat/completions"):
        base = (base if base.endswith("/v1") else base + "/v1") + "/chat/completions"
    try:
        return str(httpx.URL(base))
    except (httpx.InvalidURL, ValueError):
        return None


class VlmOcrParser:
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

    def __init__(
        self,
        *,
        config: ParserConfig | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._config = config or ParserConfig(provider_id=self.capabilities.provider_id)
        self._transport = transport

    def _client(self, timeout: float) -> httpx.Client:
        headers: dict[str, str] = {}
        if self._config.api_key:
            headers["Authorization"] = f"Bearer {self._config.api_key}"
        return httpx.Client(timeout=timeout, headers=headers, transport=self._transport)

    @property
    def model(self) -> str:
        return self._config.model or "qwen-vl-ocr"

    @property
    def completion_endpoint(self) -> str:
        endpoint = vlm_completion_url(self._config.endpoint)
        if endpoint is None:
            raise ValueError("未配置有效的 VLM OCR HTTP 端点")
        return endpoint

    def transcribe(
        self, pixels: bytes, *, timeout: float, max_bytes: int = _MAX_RESPONSE_BYTES
    ) -> VlmOcrResponse:
        """Transcribe a frozen image and retain its actual service response."""
        ok, reason = self.is_available(self._config)
        if not ok:
            raise RuntimeError(reason)
        with self._client(min(timeout, self._config.timeout_seconds)) as client:
            return self._ocr_image_bytes(client, pixels, "image/png", max_bytes=max_bytes)

    def is_available(self, config: ParserConfig) -> tuple[bool, str | None]:
        if not config.enabled:
            return False, "provider disabled in configuration"
        if vlm_completion_url(config.endpoint) is None:
            return False, f"未配置有效的 {self.capabilities.provider_id} HTTP 端点"
        if config.options.get(VLM_NEEDS_KEY_CONFIRMATION):
            return False, "请重新保存与当前 VLM OCR 端点配对的密钥"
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
        completion = vlm_completion_url(cfg.endpoint)
        assert completion is not None
        api_root = completion.removesuffix("/chat/completions")
        started = time.perf_counter()
        headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}
        last_error = "endpoint unreachable"
        try:
            with httpx.Client(
                timeout=min(cfg.timeout_seconds, 10.0),
                transport=self._transport,
            ) as client:
                checks: tuple[tuple[str, dict[str, str]], ...] = (
                    (f"{api_root}/models", headers),
                    (f"{api_root.removesuffix('/v1')}/health", {}),
                )
                for url, credentials in checks:
                    response = client.get(url, headers=credentials)
                    if response.is_success:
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

    def parse(self, source_path: Path, *, options: ParseOptions) -> ParsedDocument:
        path = Path(source_path)
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(f"Source file not found: {path}")
        ok, reason = self.is_available(self._config)
        if not ok:
            raise RuntimeError(reason or f"{self.capabilities.provider_id} unavailable")
        base_url = _normalize_base_url(self._config.endpoint)
        assert base_url is not None
        try:
            return self._parse_remote(path, base_url=base_url, options=options)
        except (RuntimeError, ModelDeadlineExceeded):
            raise
        except Exception as exc:
            logger.warning(
                "External parser %s failed on %s: %s",
                self.capabilities.provider_id,
                path.name,
                exc,
            )
            raise RuntimeError(
                f"External parser {self.capabilities.provider_id} failed: {exc}"
            ) from exc

    def _ocr_image_bytes(
        self,
        client: httpx.Client,
        image_bytes: bytes,
        media_type: str,
        *,
        max_bytes: int = _MAX_RESPONSE_BYTES,
    ) -> VlmOcrResponse:
        from ultrakb.llm_execution import active_executor
        from ultrakb.llm_usage_transport import observe_model_call

        b64 = base64.b64encode(image_bytes).decode("ascii")
        body = {
            "model": self.model,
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
        executor = active_executor()
        with observe_model_call(
            self.model,
            "ocr.transcription",
            before_send=(lambda _count: executor.reserve("ocr")) if executor else None,
            operation="ocr",
            prompt_version=VLM_OCR_POLICY,
            fingerprint=executor.fingerprint if executor else None,
        ) as observed:
            captured = bytearray()
            with client.stream("POST", self.completion_endpoint, json=body) as response:
                for chunk in response.iter_bytes(chunk_size=64 * 1024):
                    remaining = max_bytes - len(captured)
                    captured.extend(chunk[:remaining])
                    if len(chunk) > remaining:
                        response.raise_for_status()
                        return VlmOcrResponse(
                            "",
                            bytes(captured),
                            problem="VLM OCR response exceeded its byte limit",
                            archive_complete=False,
                        )
                response.raise_for_status()
            if executor is not None:
                try:
                    executor.policy.check()
                except ModelDeadlineExceeded as exc:
                    raise VlmOcrDispatchExpired(str(exc)) from exc
            if observed is not None:
                observed.finish()
            return decode_vlm_response(bytes(captured))

    def _parse_remote(
        self, source_path: Path, *, base_url: str, options: ParseOptions
    ) -> ParsedDocument:
        from ultrakb.llm_execution import ModelBudgetExceeded
        from ultrakb.locks import LockCancelled
        from ultrakb.mutation import RecoveryRequired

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
                                client, pix.tobytes("png"), "image/png"
                            ).verified_text()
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
                        except (
                            LockCancelled,
                            ModelBudgetExceeded,
                            ModelDeadlineExceeded,
                            RecoveryRequired,
                        ):
                            raise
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
                md = self._ocr_image_bytes(
                    client, source_path.read_bytes(), media_type
                ).verified_text()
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


def decode_vlm_response(raw: bytes) -> VlmOcrResponse:
    """Check the provider's terminal choice alongside its transcription."""
    from ultrakb.import_text import assess_import_text

    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError):
        return VlmOcrResponse("", raw, problem="VLM OCR returned invalid JSON")
    choices = data.get("choices") if isinstance(data, dict) else None
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return VlmOcrResponse("", raw, problem="VLM OCR response missing choices")
    choice = choices[0]
    finish = choice.get("finish_reason")
    finish = finish if isinstance(finish, str) else None
    message = choice.get("message")
    if not isinstance(message, dict):
        return VlmOcrResponse("", raw, finish, "VLM OCR response missing message")
    try:
        text = _ocr_response_text(message)
    except ValueError:
        return VlmOcrResponse("", raw, finish, "VLM OCR response has invalid text content")
    if finish != "stop":
        problem = {
            "length": "VLM OCR stopped at the output limit",
            "content_filter": "VLM OCR returned filtered content",
            "tool_calls": "VLM OCR returned a tool call",
            "function_call": "VLM OCR returned a tool call",
        }.get(finish or "", "VLM OCR did not report a valid completion")
    elif message.get("refusal") or message.get("tool_calls") or message.get("function_call"):
        problem = "VLM OCR did not return a transcription"
    elif not text or assess_import_text(text):
        problem = "VLM OCR returned no usable transcription"
    else:
        problem = None
    return VlmOcrResponse(text, raw, finish, problem)


def _ocr_response_text(message: dict) -> str:
    content = message.get("content")
    if content is None:
        return ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list) and all(
        isinstance(part, dict)
        and part.get("type", "text") in ("text", "output_text")
        and isinstance(part.get("text"), str)
        for part in content
    ):
        return "\n".join(part["text"] for part in content).strip()
    raise ValueError("VLM OCR response has invalid text content")


__all__ = ["VlmOcrParser"]
