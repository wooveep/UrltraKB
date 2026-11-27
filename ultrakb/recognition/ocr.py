"""Internal OCR boundary. Local workers and cloud jobs have distinct receipts."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from pydantic import Field, model_validator

from ultrakb.source_records import Digest, Record

if TYPE_CHECKING:
    from .runtime import RecognitionRuntime


class GenerationProfile(Record):
    backend: Literal["local_light", "cloud_full"]
    engine: str
    engine_version: str | None = None
    model: str | None = None
    deployment_version: str | None = None
    endpoint: str | None = None
    artifacts: dict[str, Digest] = Field(default_factory=dict)
    languages: tuple[str, ...] = ()
    parameters: dict = Field(default_factory=dict)
    profile_id: str = "unconfigured"

    @model_validator(mode="after")
    def transport(self):
        if self.backend == "local_light" and (not self.artifacts or self.endpoint is not None):
            raise ValueError("Local OCR requires actual artifacts and has no cloud endpoint")
        if self.backend == "cloud_full" and (not self.endpoint or not self.model):
            raise ValueError("Cloud OCR requires its actual endpoint and request model")
        return self


@dataclass(frozen=True)
class OcrInput:
    pixels: bytes = field(repr=False)
    digest: str
    width: int
    height: int
    scope: Literal["page", "image"] = "page"


@dataclass(frozen=True)
class OcrOutput:
    text: str
    raw: bytes = field(repr=False)
    profile: GenerationProfile
    lines: tuple[dict, ...] = ()
    archive_status: Literal["complete", "partial"] = "complete"
    body_verified: bool = True
    structural_gaps: tuple[str, ...] = ()
    format: str = "json"
    assets: tuple[tuple[str, bytes, str], ...] = ()
    page_verified: bool = True
    content_format: Literal["literal", "markdown"] = "literal"
    candidate_reason: str | None = None


@dataclass(frozen=True)
class OcrAttempt:
    attempt_id: str
    request_id: str
    page: int
    runtime: "RecognitionRuntime" = field(repr=False)
    region: str = "page"

    def check_stop(self):
        self.runtime.check()

    @property
    def remaining_seconds(self):
        return self.runtime.remaining_seconds()
