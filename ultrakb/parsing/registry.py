"""Pluggable parser registry with extension routing and guaranteed light fallback."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from ultrakb.parsing.builtin_light import BuiltinLightParser
from ultrakb.parsing.contracts import (
    DocumentParser,
    LayoutMode,
    ParsedDocument,
    ParseOptions,
    ParserCapabilities,
    ParserConfig,
    ParserProviderStatus,
    ProviderHealth,
)
from ultrakb.parsing.external_providers import (
    DoclingServeParser,
    MinerUApiParser,
    VlmOcrParser,
)
from ultrakb.parsing.libreoffice_provider import LocalLibreOfficeParser
from ultrakb.parsing.local_engines import DoclingLocalParser, RapidOcrLocalParser
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationMode,
    ValidationSeverity,
)

logger = logging.getLogger(__name__)


def _build_fallback_diagnostic(
    failed_provider: str,
    reason: str,
    target_path: Path,
    *,
    actual_provider: str = "builtin_light",
) -> DiagnosticItem:
    """Single source of truth for parser fallback AUTO_REPAIRED diagnostics."""
    destination = "内置轻量解析器" if actual_provider == "builtin_light" else actual_provider
    return DiagnosticItem(
        code="parser_fallback_builtin_light",
        severity=ValidationSeverity.AUTO_REPAIRED,
        stage=PipelineStage.PARSING.value,
        message=f"解析器 {failed_provider} 不可用或异常（{reason}），已自动回退至 {destination}",
        target_path=str(target_path),
        repair_action="fallback_to_builtin_light",
        recoverable=True,
        suggested_action=SuggestedAction.CONFIGURE_PARSER.value,
    )


class ParserRegistry:
    """Route documents across registered :class:`DocumentParser` providers.

    Routing rules:
    1. Explicit ``preferred_provider`` (call argument or ``options.preferred_provider``
       or registry default) is tried first when it supports the file extension.
    2. When ``options.enable_ocr`` is True, OCR-capable providers are ordered ahead
       of non-OCR providers.
    3. ``builtin_light`` always remains the terminal fallback so any enhanced
       provider failure or misconfiguration never blocks document ingestion.
    """

    def __init__(
        self,
        *,
        preferred_provider: str = "builtin_light",
    ) -> None:
        self._parsers: dict[str, DocumentParser] = {}
        self._configs: dict[str, ParserConfig] = {}
        self.preferred_provider = preferred_provider

    def register(
        self,
        parser: DocumentParser,
        config: ParserConfig | None = None,
    ) -> None:
        provider_id = parser.capabilities.provider_id
        self._parsers[provider_id] = parser
        self._configs[provider_id] = config or ParserConfig(provider_id=provider_id)

    def get(self, provider_id: str) -> DocumentParser | None:
        return self._parsers.get(provider_id)

    def get_config(self, provider_id: str) -> ParserConfig:
        return self._configs.get(provider_id, ParserConfig(provider_id=provider_id))

    def list_capabilities(self) -> list[ParserCapabilities]:
        return [parser.capabilities for parser in self._parsers.values()]

    def probe(
        self,
        provider_id: str,
        *,
        config: ParserConfig | None = None,
        active_network_probe: bool = True,
    ) -> ParserProviderStatus:
        parser = self._parsers.get(provider_id)
        if parser is None:
            raise KeyError(f"Unknown parser provider: {provider_id}")
        cfg = config or self.get_config(provider_id)
        if active_network_probe and hasattr(parser, "probe") and callable(getattr(parser, "probe")):
            return getattr(parser, "probe")(cfg)
        started = time.perf_counter()
        try:
            ok, reason = parser.is_available(cfg)
            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            health = (
                ProviderHealth.AVAILABLE
                if ok
                else ProviderHealth.DISABLED
                if not cfg.enabled
                else ProviderHealth.UNAVAILABLE
            )
            return ParserProviderStatus(
                provider_id=provider_id,
                capabilities=parser.capabilities,
                available=ok,
                health=health,
                reason=reason,
                latency_ms=latency_ms,
            )
        except Exception as exc:
            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            return ParserProviderStatus(
                provider_id=provider_id,
                capabilities=parser.capabilities,
                available=False,
                health=ProviderHealth.UNAVAILABLE,
                reason=str(exc),
                latency_ms=latency_ms,
            )

    def probe_all(self, *, active_network_probe: bool = False) -> list[ParserProviderStatus]:
        return [
            self.probe(provider_id, active_network_probe=active_network_probe)
            for provider_id in self._parsers
        ]

    def select_candidates(
        self,
        extension: str,
        *,
        preferred_provider: str | None = None,
        enable_ocr: bool = False,
    ) -> list[DocumentParser]:
        """Return ordered candidate parsers for ``extension`` ending in ``builtin_light``."""
        matching = [
            parser
            for parser in self._parsers.values()
            if parser.capabilities.supports_extension(extension)
        ]
        if not matching:
            return []

        requested = preferred_provider or self.preferred_provider
        if requested:
            # A named selection authorizes that provider and the in-process fallback.
            available = {parser.capabilities.provider_id: parser for parser in matching}
            return [
                available[pid]
                for pid in dict.fromkeys((requested, "builtin_light"))
                if pid in available
            ]
        ordered: list[DocumentParser] = []
        seen: set[str] = set()

        def _append(parser: DocumentParser) -> None:
            pid = parser.capabilities.provider_id
            if pid not in seen:
                seen.add(pid)
                ordered.append(parser)

        if enable_ocr:
            ocr_parsers = sorted(
                (p for p in matching if p.capabilities.supports_ocr),
                key=lambda p: p.capabilities.priority,
                reverse=True,
            )
            for parser in ocr_parsers:
                _append(parser)

        for parser in sorted(matching, key=lambda p: p.capabilities.priority, reverse=True):
            if parser.capabilities.provider_id != "builtin_light":
                _append(parser)

        builtin = self._parsers.get("builtin_light")
        if builtin is not None and builtin.capabilities.supports_extension(extension):
            _append(builtin)
        return ordered

    def parse(
        self,
        source_path: Path,
        *,
        options: ParseOptions | None = None,
        preferred_provider: str | None = None,
    ) -> ParsedDocument:
        """Parse ``source_path`` through the candidate chain with guaranteed fallback."""
        path = Path(source_path)
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(f"Source file not found: {path}")
        resolved_options = options or ParseOptions()
        target_provider = (
            preferred_provider or resolved_options.preferred_provider or self.preferred_provider
        )
        lenient = resolved_options.validation_mode is ValidationMode.LENIENT
        candidates = self.select_candidates(
            path.suffix,
            preferred_provider=target_provider,
            enable_ocr=resolved_options.enable_ocr,
        )
        if target_provider and not lenient:
            candidates = [p for p in candidates if p.capabilities.provider_id == target_provider]
            if not candidates:
                raise ValueError(
                    f"Parser provider {target_provider!r} does not support {path.suffix!r}"
                )
        if not candidates:
            raise ValueError(f"Unsupported file extension for parsing: {path.suffix!r}")

        failures: list[tuple[str, str]] = []
        last_error: Exception | None = None

        for idx, parser in enumerate(candidates):
            pid = parser.capabilities.provider_id
            cfg = self.get_config(pid)
            is_last = idx == len(candidates) - 1
            if pid != "builtin_light":
                ok, reason = parser.is_available(cfg)
                if not ok:
                    detail = reason or "未就绪"
                    if target_provider == pid or resolved_options.enable_ocr:
                        failures.append((pid, detail))
                    if is_last:
                        if lenient:
                            recorded = failures or [(pid, detail)]
                            diags = tuple(
                                _build_fallback_diagnostic(fp, fr, path) for fp, fr in recorded
                            )
                            return ParsedDocument(
                                markdown="",
                                pages=(),
                                assets=(),
                                layout_mode=LayoutMode.RETAINED_ONLY,
                                provider_id="builtin_light",
                                diagnostics=diags,
                                metadata={
                                    "fallback_from": recorded[0][0],
                                    "fallback_reason": recorded[0][1],
                                },
                            )
                        raise RuntimeError(
                            f"Parser provider {pid} unavailable in strict mode: {detail}"
                        )
                    continue
            try:
                doc = parser.parse(path, options=resolved_options)
                if failures:
                    fallback_diagnostics = [
                        _build_fallback_diagnostic(fp, fr, path, actual_provider=doc.provider_id)
                        for fp, fr in failures
                    ]
                    existing_codes = {(d.code, d.message) for d in doc.diagnostics}
                    unique = [
                        d for d in fallback_diagnostics if (d.code, d.message) not in existing_codes
                    ]
                    metadata = dict(doc.metadata)
                    metadata.setdefault("fallback_from", failures[0][0])
                    metadata.setdefault("fallback_reason", failures[0][1])
                    doc = replace(
                        doc,
                        diagnostics=(*unique, *doc.diagnostics) if unique else doc.diagnostics,
                        metadata=metadata,
                    )
                return doc
            except Exception as exc:
                last_error = exc
                if pid == "builtin_light":
                    raise
                logger.warning(
                    "Parser provider %s raised %s on %s; falling back",
                    pid,
                    type(exc).__name__,
                    path.name,
                )
                failures.append((pid, str(exc)))
                if is_last:
                    if lenient:
                        diags = tuple(
                            _build_fallback_diagnostic(fp, fr, path) for fp, fr in failures
                        )
                        return ParsedDocument(
                            markdown="",
                            pages=(),
                            assets=(),
                            layout_mode=LayoutMode.RETAINED_ONLY,
                            provider_id="builtin_light",
                            diagnostics=diags,
                            metadata={
                                "fallback_from": failures[0][0],
                                "fallback_reason": failures[0][1],
                            },
                        )
                    raise

        assert last_error is not None
        raise last_error


def create_default_parser_registry(
    *,
    configs: Mapping[str, ParserConfig] | None = None,
    preferred_provider: str = "builtin_light",
) -> ParserRegistry:
    """Create a :class:`ParserRegistry` pre-populated with all built-in & external providers."""
    cfg_map = dict(configs or {})
    builtin = BuiltinLightParser()
    registry = ParserRegistry(preferred_provider=preferred_provider)
    registry.register(builtin, cfg_map.get("builtin_light"))
    registry.register(
        LocalLibreOfficeParser(config=cfg_map.get("local_libreoffice"), pdf_parser=builtin),
        cfg_map.get("local_libreoffice"),
    )
    registry.register(
        DoclingLocalParser(config=cfg_map.get("docling_local")),
        cfg_map.get("docling_local"),
    )
    registry.register(
        RapidOcrLocalParser(config=cfg_map.get("rapidocr_local")),
        cfg_map.get("rapidocr_local"),
    )
    registry.register(
        MinerUApiParser(config=cfg_map.get("mineru_api")),
        cfg_map.get("mineru_api"),
    )
    registry.register(
        DoclingServeParser(config=cfg_map.get("docling_serve")),
        cfg_map.get("docling_serve"),
    )
    registry.register(
        VlmOcrParser(config=cfg_map.get("vlm_ocr")),
        cfg_map.get("vlm_ocr"),
    )
    return registry


__all__ = ["ParserRegistry", "create_default_parser_registry"]
