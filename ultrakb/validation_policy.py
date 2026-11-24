"""Stage 0 frozen validation policy and diagnostic contracts.

Pure data and enum definitions shared across ingest, compilation, storage,
and runtime layers. Must never import CLI, HTTP, desktop, or daemon layers.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any, Final


class ValidationMode(str, Enum):
    """Global or per-KB ingest/compile strictness mode."""

    LENIENT = "lenient"
    STRICT = "strict"


class ValidationSeverity(str, Enum):
    """Three-tier severity classification for ingest/compile diagnostics."""

    HARD_ERROR = "hard_error"
    AUTO_REPAIRED = "auto_repaired"
    SOFT_WARNING = "soft_warning"


class PipelineStage(str, Enum):
    """Canonical ingest and compilation pipeline stages."""

    ACQUIRING = "acquiring"
    PARSING = "parsing"
    INDEXING = "indexing"
    COMPILING_SUMMARY = "compiling_summary"
    COMPILING_PAGES = "compiling_pages"
    PUBLISHING = "publishing"


class SuggestedAction(str, Enum):
    """Machine-readable remediation hint surfaced to clients and UIs."""

    NONE = "none"
    RETRY_PAGE = "retry_page"
    RETRY_ITEM = "retry_item"
    CONFIGURE_PARSER = "configure_parser"
    CONFIGURE_CAPACITY = "configure_capacity"


DEFAULT_VALIDATION_MODE: Final[ValidationMode] = ValidationMode.LENIENT
DEFAULT_ALLOW_PARTIAL_PUBLISH: Final[bool] = True
DEFAULT_ENABLE_LLM_LINK_DISAMBIGUATION: Final[bool] = False
DEFAULT_CONSERVATIVE_CONTEXT_WINDOW: Final[int] = 65_536
DEFAULT_INPUT_CHANGED_RETRIES: Final[int] = 3
DEFAULT_FALLBACK_ENCODINGS: Final[tuple[str, ...]] = ("utf-8", "gb18030")

VALID_PIPELINE_STAGES: Final[frozenset[str]] = frozenset(s.value for s in PipelineStage)
VALID_SUGGESTED_ACTIONS: Final[frozenset[str]] = frozenset(a.value for a in SuggestedAction)

_DIAGNOSTIC_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(
    {
        "code",
        "severity",
        "stage",
        "message",
        "target_path",
        "repair_action",
        "recoverable",
        "suggested_action",
    }
)
_DIAGNOSTIC_REQUIRED_KEYS: Final[frozenset[str]] = frozenset(
    {"code", "severity", "stage", "message"}
)


def parse_validation_mode(
    value: ValidationMode | str | None,
    *,
    default: ValidationMode = DEFAULT_VALIDATION_MODE,
) -> ValidationMode:
    """Validate and coerce a raw value into a ``ValidationMode``."""
    if value is None:
        return default
    if isinstance(value, ValidationMode):
        return value
    if not isinstance(value, str):
        raise ValueError(f"validation mode must be a string, got {type(value).__name__}")
    normalized = value.strip().lower()
    try:
        return ValidationMode(normalized)
    except ValueError as exc:
        valid = ", ".join(m.value for m in ValidationMode)
        raise ValueError(f"invalid validation mode {value!r}; expected one of: {valid}") from exc


def _require_non_empty_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


def _require_optional_non_empty_str(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be None or a non-empty string")
    return value


@dataclass(frozen=True)
class DiagnosticItem:
    """Structured diagnostic produced during ingest, parsing, or compilation."""

    code: str
    severity: ValidationSeverity
    stage: str
    message: str
    target_path: str | None = None
    repair_action: str | None = None
    recoverable: bool = False
    suggested_action: str = SuggestedAction.NONE.value

    def __post_init__(self) -> None:
        _require_non_empty_str(self.code, "code")
        if not isinstance(self.severity, ValidationSeverity):
            raise TypeError(
                f"severity must be a ValidationSeverity, got {type(self.severity).__name__}"
            )
        stage_value = self.stage.value if isinstance(self.stage, PipelineStage) else self.stage
        if not isinstance(stage_value, str) or stage_value not in VALID_PIPELINE_STAGES:
            valid_stages = ", ".join(s.value for s in PipelineStage)
            raise ValueError(f"invalid stage {self.stage!r}; expected one of: {valid_stages}")
        object.__setattr__(self, "stage", stage_value)

        _require_non_empty_str(self.message, "message")
        _require_optional_non_empty_str(self.target_path, "target_path")
        _require_optional_non_empty_str(self.repair_action, "repair_action")

        if not isinstance(self.recoverable, bool):
            raise TypeError(f"recoverable must be a bool, got {type(self.recoverable).__name__}")

        action_value = (
            self.suggested_action.value
            if isinstance(self.suggested_action, SuggestedAction)
            else self.suggested_action
        )
        if not isinstance(action_value, str) or action_value not in VALID_SUGGESTED_ACTIONS:
            valid_actions = ", ".join(a.value for a in SuggestedAction)
            raise ValueError(
                f"invalid suggested_action {self.suggested_action!r}; "
                f"expected one of: {valid_actions}"
            )
        object.__setattr__(self, "suggested_action", action_value)

    def to_dict(self) -> dict[str, Any]:
        """Serialize into a JSON-compatible dictionary."""
        return {
            "code": self.code,
            "severity": self.severity.value,
            "stage": self.stage,
            "message": self.message,
            "target_path": self.target_path,
            "repair_action": self.repair_action,
            "recoverable": self.recoverable,
            "suggested_action": self.suggested_action,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DiagnosticItem:
        """Validate and deserialize a dictionary into a ``DiagnosticItem``."""
        if not isinstance(data, Mapping):
            raise TypeError(f"DiagnosticItem payload must be a mapping, got {type(data).__name__}")

        keys = set(data.keys())
        missing = sorted(_DIAGNOSTIC_REQUIRED_KEYS - keys)
        if missing:
            raise ValueError(f"missing required DiagnosticItem fields: {', '.join(missing)}")
        unknown = sorted(keys - _DIAGNOSTIC_ALLOWED_KEYS)
        if unknown:
            raise ValueError(f"unexpected DiagnosticItem fields: {', '.join(unknown)}")

        raw_severity = data["severity"]
        if isinstance(raw_severity, ValidationSeverity):
            severity = raw_severity
        elif isinstance(raw_severity, str):
            try:
                severity = ValidationSeverity(raw_severity)
            except ValueError as exc:
                valid = ", ".join(s.value for s in ValidationSeverity)
                raise ValueError(
                    f"invalid severity {raw_severity!r}; expected one of: {valid}"
                ) from exc
        else:
            raise TypeError(f"severity must be a string, got {type(raw_severity).__name__}")

        raw_recoverable = data.get("recoverable", False)
        if not isinstance(raw_recoverable, bool):
            raise TypeError(f"recoverable must be a bool, got {type(raw_recoverable).__name__}")

        return cls(
            code=data["code"],
            severity=severity,
            stage=data["stage"],
            message=data["message"],
            target_path=data.get("target_path"),
            repair_action=data.get("repair_action"),
            recoverable=raw_recoverable,
            suggested_action=data.get("suggested_action", SuggestedAction.NONE.value),
        )


@dataclass(frozen=True)
class ValidationPolicy:
    """Resolved validation behavior derived from ``ValidationMode`` and overrides."""

    mode: ValidationMode = DEFAULT_VALIDATION_MODE
    allow_partial_publish: bool = DEFAULT_ALLOW_PARTIAL_PUBLISH
    enable_llm_link_disambiguation: bool = DEFAULT_ENABLE_LLM_LINK_DISAMBIGUATION
    conservative_context_window: int = DEFAULT_CONSERVATIVE_CONTEXT_WINDOW
    input_changed_retries: int = DEFAULT_INPUT_CHANGED_RETRIES

    def __post_init__(self) -> None:
        if not isinstance(self.mode, ValidationMode):
            raise TypeError(f"mode must be a ValidationMode, got {type(self.mode).__name__}")
        if not isinstance(self.allow_partial_publish, bool):
            raise TypeError("allow_partial_publish must be a bool")
        if not isinstance(self.enable_llm_link_disambiguation, bool):
            raise TypeError("enable_llm_link_disambiguation must be a bool")
        if (
            isinstance(self.conservative_context_window, bool)
            or not isinstance(self.conservative_context_window, int)
            or self.conservative_context_window <= 0
        ):
            raise ValueError("conservative_context_window must be a positive integer")
        if (
            isinstance(self.input_changed_retries, bool)
            or not isinstance(self.input_changed_retries, int)
            or self.input_changed_retries < 0
        ):
            raise ValueError("input_changed_retries must be a non-negative integer")

    @property
    def is_strict(self) -> bool:
        return self.mode is ValidationMode.STRICT

    @classmethod
    def for_mode(cls, mode: ValidationMode | str | None = None) -> ValidationPolicy:
        """Build the canonical default policy for the requested mode."""
        resolved = parse_validation_mode(mode)
        if resolved is ValidationMode.STRICT:
            return cls(
                mode=ValidationMode.STRICT,
                allow_partial_publish=False,
                enable_llm_link_disambiguation=True,
                conservative_context_window=DEFAULT_CONSERVATIVE_CONTEXT_WINDOW,
                input_changed_retries=0,
            )
        return cls(mode=ValidationMode.LENIENT)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "allow_partial_publish": self.allow_partial_publish,
            "enable_llm_link_disambiguation": self.enable_llm_link_disambiguation,
            "conservative_context_window": self.conservative_context_window,
            "input_changed_retries": self.input_changed_retries,
        }


__all__ = [
    "DEFAULT_ALLOW_PARTIAL_PUBLISH",
    "DEFAULT_CONSERVATIVE_CONTEXT_WINDOW",
    "DEFAULT_ENABLE_LLM_LINK_DISAMBIGUATION",
    "DEFAULT_FALLBACK_ENCODINGS",
    "DEFAULT_INPUT_CHANGED_RETRIES",
    "DEFAULT_VALIDATION_MODE",
    "DiagnosticItem",
    "PipelineStage",
    "SuggestedAction",
    "VALID_PIPELINE_STAGES",
    "VALID_SUGGESTED_ACTIONS",
    "ValidationMode",
    "ValidationPolicy",
    "ValidationSeverity",
    "parse_validation_mode",
]
