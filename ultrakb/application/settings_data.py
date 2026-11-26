"""Validated settings values shared by the application adapters.

A patch retains omitted fields separately from explicit nulls. Credentials
use SecretStr to keep accidental representations from exposing their values.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, SecretStr, StrictBool, field_validator

from ultrakb.pending.records import ExecutionBudget
from ultrakb.processing_policy import ModelCapacity, PdfLimit
from ultrakb.recognition_config import OcrConfig, VisionConfig


class _KbConfigWritable(BaseModel):
    """Typed schema for the writable ``config.yaml`` fields.

    All fields are optional so a partial merge-patch validates. Used to reject
    a wrong-typed config VALUE with a 400 BEFORE it is persisted: a bad value
    that reached disk would make every future ``read_kb_config`` re-read it and
    500 (persisted corruption + endpoint DoS). Types MUST match what
    ``read_kb_config``/``KbConfigResponse`` read back.
    """

    model: str | None = None
    index_model: str | None = None
    index_reasoning_effort: Literal["default", "low", "none"] | None = None
    compile_profile: Literal["standard", "fast"] | None = None
    compile_concurrency: int | None = Field(default=None, ge=1, le=16, strict=True)
    document_summary_concurrency: int | None = Field(default=None, ge=1, le=12, strict=True)
    model_policy: dict[str, Any] | None = None
    ocr: OcrConfig | None = None
    vision: VisionConfig | None = None
    extraction_budget: ExecutionBudget | None = None
    office_runtime_path: str | None = None
    office_timeout_seconds: int | None = Field(default=None, ge=1, le=3600, strict=True)
    download_remote_assets: StrictBool | None = None
    language: str | None = None
    answer_style: Literal["natural", "concise", "audit"] | None = None
    answer_temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    answer_reasoning_effort: Literal["default", "none", "low", "medium", "high"] | None = None
    pageindex_threshold: int | None = None
    pdf_short_max_pages: int | None = Field(default=None, ge=0)
    model_capacity: ModelCapacity | None = None
    # Entity-type vocabulary for extraction. A list REPLACES the layer below; an
    # explicit null reverts to inherited. Values are cleaned/deduped and "other"
    # is always ensured at read time (config.resolve_entity_types).
    entity_types: list[str] | None = None

    @field_validator("index_model")
    @classmethod
    def nonempty_index_model(cls, value):
        if value is not None and not value.strip():
            raise ValueError("index_model must be a nonempty string")
        return value.strip() if isinstance(value, str) else value

    @field_validator("model_policy")
    @classmethod
    def valid_model_policy(cls, value):
        if value is not None:
            from ultrakb.config_validation import validate_model_policy

            validate_model_policy({"model_policy": value})
        return value

    @field_validator("answer_temperature", mode="before")
    @classmethod
    def reject_boolean_temperature(cls, value):
        if isinstance(value, bool):
            raise ValueError("answer_temperature must be a number, not a boolean")
        return value

    @field_validator("pageindex_threshold", "pdf_short_max_pages", mode="before")
    @classmethod
    def reject_boolean_limits(cls, value):
        if isinstance(value, bool):
            raise ValueError("PDF page limits must be integers, not booleans")
        return value

    @field_validator("office_runtime_path")
    @classmethod
    def absolute_runtime(cls, value):
        from pathlib import Path

        if value is not None and not Path(value).is_absolute():
            raise ValueError("Office runtime must use an absolute path")
        return value


# Single source of truth for the writable config keys (derived from the model
# above so the two never drift).
_KB_CONFIG_WRITABLE_KEYS = set(_KbConfigWritable.model_fields)


class GlobalConfigValues(BaseModel):
    """Raw global-layer values (null where global.yaml is silent)."""

    model: str | None = None
    index_model: str | None = None
    index_reasoning_effort: Literal["default", "low", "none"] | None = None
    compile_profile: Literal["standard", "fast"] | None = None
    compile_concurrency: int | None = None
    document_summary_concurrency: int | None = None
    model_policy: dict[str, Any] | None = None
    ocr: OcrConfig | None = None
    vision: VisionConfig | None = None
    extraction_budget: ExecutionBudget | None = None
    office_runtime_path: str | None = None
    office_timeout_seconds: int | None = None
    download_remote_assets: StrictBool | None = None
    language: str | None = None
    answer_style: Literal["natural", "concise", "audit"] | None = None
    answer_temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    answer_reasoning_effort: Literal["default", "none", "low", "medium", "high"] | None = None
    pageindex_threshold: int | None = None
    pdf_short_max_pages: int | None = None
    model_capacity: ModelCapacity | None = None
    entity_types: list[str] | None = None


class GlobalConfigResponse(BaseModel):
    ocr: OcrConfig = Field(default_factory=OcrConfig)
    vision: VisionConfig = Field(default_factory=VisionConfig)
    ocr_has_key: bool = False
    vision_has_key: bool = False
    extraction_budget: ExecutionBudget = Field(default_factory=ExecutionBudget)
    office_runtime_path: str | None = None
    office_timeout_seconds: int = 120
    download_remote_assets: bool = False
    capacity: dict = Field(default_factory=dict)
    model: str
    index_model: str | None = None
    index_reasoning_effort: Literal["default", "low", "none"] | None = None
    compile_profile: Literal["standard", "fast"] = "standard"
    compile_concurrency: int = 6
    document_summary_concurrency: int = 4
    model_policy: dict[str, Any] | None = None
    language: str
    answer_style: Literal["natural", "concise", "audit"] = "natural"
    answer_temperature: float | None = None
    answer_reasoning_effort: Literal["default", "none", "low", "medium", "high"] | None = None
    pageindex_threshold: int
    pdf_short_max_pages: int
    pdf_limit: PdfLimit
    model_capacity: ModelCapacity | None = None
    # Effective global entity-type vocabulary (cleaned; always includes "other").
    entity_types: list[str]
    # Effective KB root that kb_root_dir() would return (env ULTRAKB_KB_ROOT >
    # global.yaml kb_root > default <config>/kbs). kb_root_env_pinned is True
    # when ULTRAKB_KB_ROOT is set — a global.yaml kb_root is then ineffective, so
    # the UI can note that editing it won't take effect on this server.
    kb_root: str
    kb_root_env_pinned: bool
    # Global-default credentials read from ~/.config/ultrakb/.env (the
    # lowest-precedence credential source). openai_api_base is plaintext (a
    # config value, not a secret); has_api_key is a presence flag only — the raw
    # key value is NEVER returned by the API. Mirrors KbConfigResponse.
    openai_api_base: str | None
    has_api_key: bool


class GlobalConfigPatchRequest(BaseModel):
    ocr_api_key: SecretStr | None = None
    vision_api_key: SecretStr | None = None
    config: dict[str, Any] | None = None
    # Global-default credentials (mirrors KbConfigPatchRequest). Merge-patch
    # semantics via model_fields_set: an ABSENT field is left unchanged, an
    # explicit null CLEARS it. api_key is a SecretStr so its value never lands
    # in logs/reprs.
    api_key: SecretStr | None = None
    openai_api_base: str | None = None
    # RFC 7386 merge-patch (via model_fields_set): a string SETS global.yaml
    # `kb_root`, an explicit null REMOVES it (revert to the default root), and an
    # absent field leaves it unchanged. NOT a credential — persisted to
    # global.yaml, never the .env. Env ULTRAKB_KB_ROOT still overrides at runtime.
    kb_root: str | None = None


class KbConfigResponse(BaseModel):
    ocr: OcrConfig = Field(default_factory=OcrConfig)
    vision: VisionConfig = Field(default_factory=VisionConfig)
    ocr_has_key: bool = False
    vision_has_key: bool = False
    extraction_budget: ExecutionBudget = Field(default_factory=ExecutionBudget)
    office_runtime_path: str | None = None
    office_timeout_seconds: int = 120
    download_remote_assets: bool = False
    capacity: dict = Field(default_factory=dict)
    model: str
    index_model: str | None = None
    index_reasoning_effort: Literal["default", "low", "none"] | None = None
    compile_profile: Literal["standard", "fast"] = "standard"
    compile_concurrency: int = 6
    document_summary_concurrency: int = 4
    model_policy: dict[str, Any] | None = None
    language: str
    answer_style: Literal["natural", "concise", "audit"] = "natural"
    answer_temperature: float | None = None
    answer_reasoning_effort: Literal["default", "none", "low", "medium", "high"] | None = None
    pageindex_threshold: int
    pdf_short_max_pages: int
    pdf_limit: PdfLimit
    model_capacity: ModelCapacity | None = None
    # Effective entity-type vocabulary (cleaned; always includes "other").
    entity_types: list[str]
    openai_api_base: str | None
    has_api_key: bool
    # Additive (non-breaking): which layer supplied each scalar's effective
    # value, and the raw global-layer values for the "继承 · 全局(値)" badge.
    sources: dict[str, Literal["kb", "global", "default"]]
    global_values: GlobalConfigValues


class KbConfigPatchRequest(BaseModel):
    ocr_api_key: SecretStr | None = None
    vision_api_key: SecretStr | None = None
    kb: str
    config: dict[str, Any] | None = None
    api_key: SecretStr | None = None
    openai_api_base: str | None = None


class SettingsView(BaseModel):
    """Display values and provenance; no credential plaintext crosses this seam."""

    values: GlobalConfigResponse | KbConfigResponse
    sources: dict[str, str]
    capacity: dict = Field(default_factory=dict)
