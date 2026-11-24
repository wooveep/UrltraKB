"""Stage 0 frozen runtime SSE event contract (``ultrakb.runtime.event.v1``).

Pure Pydantic v2 models shared between the Python Sidecar runtime event bus
and desktop/API SSE consumers. Must never import CLI, HTTP, desktop, or Qt.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Final, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_serializer,
    field_validator,
    model_validator,
)

from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationSeverity,
)

RUNTIME_EVENT_SCHEMA: Final[Literal["ultrakb.runtime.event.v1"]] = "ultrakb.runtime.event.v1"


class RuntimeEventType(str, Enum):
    """Frozen event discriminator set for ``ultrakb.runtime.event.v1``."""

    TASK_UPDATED = "task.updated"
    UNIT_STAGE = "unit.stage"
    UNIT_PAGE_COMPLETED = "unit.page_completed"
    UNIT_DIAGNOSTIC = "unit.diagnostic"
    UNIT_HEARTBEAT = "unit.heartbeat"
    UNIT_FINISHED = "unit.finished"
    CHAT_DELTA = "chat.delta"
    CHAT_TOOL_CALL = "chat.tool_call"
    CHAT_TOOL_DONE = "chat.tool_done"
    CHAT_FINAL = "chat.final"
    WATCH_UPDATED = "watch.updated"
    LOG_ENTRY = "log.entry"


LogLevel = Literal["debug", "info", "warning", "error"]


class EventProgress(BaseModel):
    """Structured progress payload attached to task or unit events."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    current: StrictInt = Field(ge=0)
    total: StrictInt | None = Field(default=None, ge=0)
    unit: StrictStr = Field(default="items", min_length=1)
    percent: StrictFloat | StrictInt | None = Field(default=None, ge=0.0, le=100.0)

    @model_validator(mode="after")
    def _validate_bounds(self) -> EventProgress:
        if self.total is not None and self.current > self.total:
            raise ValueError("progress.current cannot exceed progress.total")
        return self


class EventUsage(BaseModel):
    """Token and LLM call usage metrics reported alongside runtime events."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    prompt_tokens: StrictInt = Field(default=0, ge=0)
    completion_tokens: StrictInt = Field(default=0, ge=0)
    calls: StrictInt = Field(default=0, ge=0)


class EventDiagnostic(BaseModel):
    """Diagnostic payload carried by ``unit.diagnostic`` and summary events."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: StrictStr = Field(min_length=1)
    severity: ValidationSeverity
    message: StrictStr = Field(min_length=1)
    stage: PipelineStage | None = None
    target_path: StrictStr | None = None
    repair_action: StrictStr | None = None
    recoverable: StrictBool = False
    suggested_action: SuggestedAction = SuggestedAction.NONE

    @field_validator("code", "message")
    @classmethod
    def _reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("field must not be blank")
        return value

    @field_validator("target_path", "repair_action")
    @classmethod
    def _reject_blank_optional(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("optional string field must not be blank")
        return value

    @classmethod
    def from_diagnostic_item(cls, item: DiagnosticItem) -> EventDiagnostic:
        """Create an ``EventDiagnostic`` from a core ``DiagnosticItem``."""
        return cls(
            code=item.code,
            severity=item.severity,
            message=item.message,
            stage=PipelineStage(item.stage),
            target_path=item.target_path,
            repair_action=item.repair_action,
            recoverable=item.recoverable,
            suggested_action=SuggestedAction(item.suggested_action),
        )

    def to_diagnostic_item(
        self,
        *,
        fallback_stage: PipelineStage | None = None,
    ) -> DiagnosticItem:
        """Convert back to a core ``DiagnosticItem`` using stage or fallback."""
        resolved_stage = self.stage or fallback_stage
        if resolved_stage is None:
            raise ValueError("stage is required to convert EventDiagnostic to DiagnosticItem")
        return DiagnosticItem(
            code=self.code,
            severity=self.severity,
            stage=resolved_stage.value,
            message=self.message,
            target_path=self.target_path,
            repair_action=self.repair_action,
            recoverable=self.recoverable,
            suggested_action=self.suggested_action.value,
        )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class RuntimeEvent(BaseModel):
    """Frozen ``ultrakb.runtime.event.v1`` envelope for SSE streaming."""

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    schema_version: Literal["ultrakb.runtime.event.v1"] = Field(
        default=RUNTIME_EVENT_SCHEMA,
        alias="schema",
        serialization_alias="schema",
    )
    seq: StrictInt = Field(ge=1)
    ts: datetime = Field(default_factory=_utc_now)
    type: RuntimeEventType
    kb_id: StrictStr | None = None
    task_id: StrictStr | None = None
    source_id: StrictStr | None = None
    session_id: StrictStr | None = None
    stage: PipelineStage | None = None
    status: StrictStr | None = None
    message: StrictStr | None = None
    level: LogLevel | None = None
    progress: EventProgress | None = None
    diagnostic: EventDiagnostic | None = None
    usage: EventUsage | None = None
    payload: dict[str, Any] | None = None

    @field_validator("ts")
    @classmethod
    def _ensure_utc_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("ts must be timezone-aware")
        return value.astimezone(timezone.utc)

    @field_serializer("ts")
    def _serialize_ts(self, value: datetime) -> str:
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    @model_validator(mode="after")
    def _validate_event_invariants(self) -> RuntimeEvent:
        if self.type is RuntimeEventType.UNIT_DIAGNOSTIC and self.diagnostic is None:
            raise ValueError("unit.diagnostic events require a diagnostic payload")
        if self.type is RuntimeEventType.UNIT_STAGE and self.stage is None:
            raise ValueError("unit.stage events require a stage")
        return self

    def to_wire_dict(self) -> dict[str, Any]:
        """Serialize into the canonical wire JSON dictionary."""
        return self.model_dump(mode="json", by_alias=True, exclude_none=True)

    def to_sse_payload(self) -> str:
        """Encode as a single Server-Sent Events (SSE) wire frame."""
        encoded = json.dumps(
            self.to_wire_dict(),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return f"id: {self.seq}\nevent: {self.type.value}\ndata: {encoded}\n\n"


__all__ = [
    "EventDiagnostic",
    "EventProgress",
    "EventUsage",
    "LogLevel",
    "RUNTIME_EVENT_SCHEMA",
    "RuntimeEvent",
    "RuntimeEventType",
]
