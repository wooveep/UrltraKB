"""Stage 0 frozen contracts for pluggable document parsing providers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from enum import Enum
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from ultrakb.validation_policy import DEFAULT_VALIDATION_MODE, DiagnosticItem, ValidationMode


class LayoutMode(str, Enum):
    FIXED_LAYOUT = "fixed_layout"
    STRUCTURED_MARKDOWN = "structured_markdown"
    FALLBACK_TEXT = "fallback_text"
    RETAINED_ONLY = "retained_only"


class ProviderHealth(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    DEGRADED = "degraded"
    DISABLED = "disabled"


def _normalize_extension(ext: str) -> str:
    if not isinstance(ext, str) or not ext.strip():
        raise ValueError("extension must be a non-empty string")
    cleaned = ext.strip().lower()
    cleaned = cleaned if cleaned.startswith(".") else f".{cleaned}"
    if len(cleaned) < 2 or any(ch.isspace() for ch in cleaned):
        raise ValueError(f"invalid file extension: {ext!r}")
    return cleaned


def _check_non_empty(obj: object, *names: str) -> None:
    for name in names:
        val = getattr(obj, name)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"{name} must be a non-empty string")


def _check_bools(obj: object, *names: str) -> None:
    for name in names:
        if not isinstance(getattr(obj, name), bool):
            raise TypeError(f"{name} must be a bool")


def _check_pos_int(val: Any, name: str) -> None:
    if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
        raise ValueError(f"{name} must be a positive integer")


def _check_pos_num(val: Any, name: str) -> None:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or val <= 0:
        raise ValueError(f"{name} must be a positive number")


def _serialize(val: Any) -> Any:
    if isinstance(val, Enum):
        return val.value
    if isinstance(val, Path):
        return val.as_posix()
    if hasattr(val, "to_dict"):
        return val.to_dict()
    if isinstance(val, tuple):
        return [_serialize(item) for item in val]
    if isinstance(val, Mapping):
        return dict(val)
    return val


def _to_dict(obj: Any, *, exclude: frozenset[str] = frozenset()) -> dict[str, Any]:
    return {f.name: _serialize(getattr(obj, f.name)) for f in fields(obj) if f.name not in exclude}


@dataclass(frozen=True)
class ParserCapabilities:
    """Declarative capability descriptor exposed by every DocumentParser."""

    provider_id: str
    extensions: tuple[str, ...]
    supports_layout_pdf: bool
    supports_ocr: bool
    requires_network: bool
    display_name: str = ""
    priority: int = 100

    def __post_init__(self) -> None:
        _check_non_empty(self, "provider_id")
        if not self.extensions:
            raise ValueError("extensions must contain at least one file extension")
        normalized = tuple(dict.fromkeys(_normalize_extension(ext) for ext in self.extensions))
        object.__setattr__(self, "extensions", normalized)
        _check_bools(self, "supports_layout_pdf", "supports_ocr", "requires_network")
        if isinstance(self.priority, bool) or not isinstance(self.priority, int):
            raise TypeError("priority must be an int")

    def supports_extension(self, ext: str) -> bool:
        try:
            return _normalize_extension(ext) in self.extensions
        except ValueError:
            return False

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


@dataclass(frozen=True)
class ParserConfig:
    """Provider-specific runtime configuration passed to availability probes."""

    provider_id: str
    enabled: bool = True
    endpoint: str | None = None
    api_key: str | None = field(default=None, repr=False)
    model: str | None = None
    executable_path: str | None = None
    timeout_seconds: float = 120.0
    options: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _check_non_empty(self, "provider_id")
        _check_bools(self, "enabled")
        _check_pos_num(self.timeout_seconds, "timeout_seconds")


@dataclass(frozen=True)
class ParseOptions:
    """Per-invocation parsing controls passed to ``DocumentParser.parse``."""

    validation_mode: ValidationMode = DEFAULT_VALIDATION_MODE
    enable_ocr: bool = False
    extract_assets: bool = True
    preserve_layout: bool = True
    page_range: tuple[int, int] | None = None
    max_pages: int | None = None
    timeout_seconds: float | None = None
    preferred_provider: str | None = None
    asset_output_dir: Path | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.validation_mode, ValidationMode):
            raise TypeError("validation_mode must be a ValidationMode")
        _check_bools(self, "enable_ocr", "extract_assets", "preserve_layout")
        if self.page_range is not None:
            if len(self.page_range) != 2:
                raise ValueError("page_range must be a (start, end) 2-tuple")
            _check_pos_int(self.page_range[0], "page_range[0]")
            _check_pos_int(self.page_range[1], "page_range[1]")
            if self.page_range[0] > self.page_range[1]:
                raise ValueError("page_range start must be <= end")
        if self.max_pages is not None:
            _check_pos_int(self.max_pages, "max_pages")
        if self.timeout_seconds is not None:
            _check_pos_num(self.timeout_seconds, "timeout_seconds")


@dataclass(frozen=True)
class ParsedPage:
    """Structured content for a single 1-based page."""

    page_number: int
    markdown: str
    text: str = ""
    width: float | None = None
    height: float | None = None
    ocr_applied: bool = False
    has_images: bool = False
    asset_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _check_pos_int(self.page_number, "page_number")
        if not isinstance(self.markdown, str) or not isinstance(self.text, str):
            raise TypeError("markdown and text must be str")
        for attr in ("width", "height"):
            if (val := getattr(self, attr)) is not None:
                _check_pos_num(val, attr)
        _check_bools(self, "ocr_applied", "has_images")

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


@dataclass(frozen=True)
class ExtractedAsset:
    """Image, figure, or embedded binary asset produced during parsing."""

    asset_id: str
    media_type: str
    filename: str
    page_number: int | None = None
    sha256: str | None = None
    storage_path: Path | None = None
    data: bytes | None = None
    width: int | None = None
    height: int | None = None
    caption: str | None = None

    def __post_init__(self) -> None:
        _check_non_empty(self, "asset_id", "media_type", "filename")
        for attr in ("page_number", "width", "height"):
            if (val := getattr(self, attr)) is not None:
                _check_pos_int(val, attr)

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self, exclude=frozenset({"data"}))


@dataclass(frozen=True)
class ParsedDocument:
    """Unified output returned by any ``DocumentParser`` implementation."""

    markdown: str
    pages: tuple[ParsedPage, ...]
    assets: tuple[ExtractedAsset, ...]
    layout_mode: LayoutMode | str
    provider_id: str
    diagnostics: tuple[DiagnosticItem, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.markdown, str):
            raise TypeError("markdown must be a str")
        _check_non_empty(self, "provider_id")
        if isinstance(self.layout_mode, LayoutMode):
            mode = self.layout_mode
        elif isinstance(self.layout_mode, str):
            try:
                mode = LayoutMode(self.layout_mode)
            except ValueError as exc:
                valid = ", ".join(m.value for m in LayoutMode)
                raise ValueError(
                    f"invalid layout_mode {self.layout_mode!r}; expected one of: {valid}"
                ) from exc
        else:
            raise TypeError("layout_mode must be a LayoutMode or str")
        object.__setattr__(self, "layout_mode", mode)

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


@dataclass(frozen=True)
class ParserProviderStatus:
    """Probe result surfaced by settings and health endpoints."""

    provider_id: str
    capabilities: ParserCapabilities
    available: bool
    health: ProviderHealth = ProviderHealth.AVAILABLE
    reason: str | None = None
    version: str | None = None
    latency_ms: float | None = None

    def __post_init__(self) -> None:
        _check_non_empty(self, "provider_id")
        if self.provider_id != self.capabilities.provider_id:
            raise ValueError("provider_id must match capabilities.provider_id")
        _check_bools(self, "available")
        if not isinstance(self.health, ProviderHealth):
            raise TypeError("health must be a ProviderHealth")
        if self.latency_ms is not None and (
            isinstance(self.latency_ms, bool)
            or not isinstance(self.latency_ms, (int, float))
            or self.latency_ms < 0
        ):
            raise ValueError("latency_ms must be a non-negative number")

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


@runtime_checkable
class DocumentParser(Protocol):
    """Pluggable document parser provider interface."""

    capabilities: ParserCapabilities

    def is_available(self, config: ParserConfig) -> tuple[bool, str | None]: ...

    def parse(self, source_path: Path, *, options: ParseOptions) -> ParsedDocument: ...


__all__ = [
    "DocumentParser",
    "ExtractedAsset",
    "LayoutMode",
    "ParseOptions",
    "ParsedDocument",
    "ParsedPage",
    "ParserCapabilities",
    "ParserConfig",
    "ParserProviderStatus",
    "ProviderHealth",
]
