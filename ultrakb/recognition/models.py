"""Immutable recognition evidence; transport facts never imply usable content."""

from typing import Literal

from pydantic import Field, model_validator

from ultrakb.source_records import Digest, Record, RecordId

Classification = Literal["scan_only", "mixed_or_native", "unresolved"]
Gate = Literal["ready", "ready_with_gaps", "paused_required_body_gap", "no_usable_content"]


class RecognitionSettings(Record):
    ocr: Literal["off", "auto"] = "off"
    route: Literal["local_light", "cloud_full"] = "local_light"
    vision: bool = False
    max_pages: int = Field(default=500, ge=1, le=10000)
    max_bytes: int = Field(default=128 * 1024 * 1024, ge=1)
    max_pixels: int = Field(default=12_000_000, ge=1)
    max_output_bytes: int = Field(default=16 * 1024 * 1024, ge=1)
    max_ocr_calls: int = Field(default=500, ge=0, le=10000)
    max_vision_calls: int = Field(default=16, ge=0, le=1000)
    max_seconds: float = Field(default=600.0, gt=0, le=86400)
    native_min_characters: int = Field(default=32, ge=1)
    blank_ink_fraction: float = Field(default=0.00001, ge=0, le=0.001)
    profile: str = "unconfigured"
    vision_profile: str = "unconfigured"
    max_cloud_requests: int = Field(default=2048, ge=0, le=100000)
    max_download_bytes: int = Field(default=128 * 1024 * 1024, ge=0)
    poll_interval: float = Field(default=0.2, ge=0, le=60)


class Asset(Record):
    digest: Digest
    media_type: str
    byte_count: int = Field(ge=0)


class PhysicalPage(Record):
    page: int = Field(ge=1)
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    rotation: Literal[0, 90, 180, 270]
    image: Asset
    native_text: str
    native_reliable: bool
    native_basis: Literal["pixel_verified_layer", "visible_native"] | None = None
    required_body: bool
    no_body_basis: Literal["pixel_blank"] | None = None
    ink_fraction: float = Field(ge=0, le=1)


class Evidence(Record):
    evidence_id: Digest
    page: int = Field(ge=1)
    region: str = "page"
    kind: Literal["native_text", "ocr_transcription", "visual_description"]
    text: str = Field(min_length=1)
    text_format: Literal["literal", "markdown"] = "literal"
    precision: Literal["page", "region"] = "page"
    bbox: tuple[float, float, float, float] | None = None
    result_digest: Digest | None = None
    uncertainty: tuple[str, ...] = ()

    @model_validator(mode="after")
    def location(self):
        if self.precision == "region" and self.bbox is None:
            raise ValueError("Region evidence requires verified original coordinates")
        if self.bbox is not None:
            x0, y0, x1, y1 = self.bbox
            if not 0 <= x0 < x1 or not 0 <= y0 < y1:
                raise ValueError("Invalid original region")
        return self


class RecognitionGap(Record):
    page: int = Field(ge=1)
    region: str = "page"
    kind: Literal["body", "structure", "description", "archive"] = "body"
    status: Literal["not_attempted", "not_required", "failed", "unverified"]
    required: bool
    reason: str
    basis: Literal["pixel_blank", "verified_wordless_figure"] | None = None

    @model_validator(mode="after")
    def positive_no_body(self):
        if self.status == "not_required" and self.basis is None:
            raise ValueError("No-body claims require positive evidence for this scope")
        return self


class VisualDescription(Record):
    description: str = Field(min_length=12)
    objects: tuple[str, ...] = Field(min_length=1)
    relations: tuple[str, ...] = ()
    contains_text: Literal["yes", "no", "uncertain"]
    uncertainties: tuple[str, ...] = ()

    @model_validator(mode="after")
    def concrete(self):
        if any(not name.strip() for name in self.objects) or self.description.strip().lower() in {
            "an image is shown",
            "this is an image",
            "a picture of something",
        }:
            raise ValueError("A visual observation must identify concrete visible objects")
        return self


class FigureInput(Record):
    page: int = Field(ge=1)
    ordinal: int = Field(ge=0)
    image: Asset
    bbox: tuple[float, float, float, float] | None
    entire_body: bool = False
    has_text_candidate: bool = False
    transcription: str = ""
    transcription_result: Digest | None = None
    description: VisualDescription | None = None
    description_result: Digest | None = None
    receipt_id: str | None = None
    status: Literal["not_attempted", "success", "failed", "unverified"] = "not_attempted"

    @model_validator(mode="after")
    def verified_description(self):
        if self.status == "success" and (
            self.description is None or self.description_result is None or self.receipt_id is None
        ):
            raise ValueError(
                "Successful descriptions require fixed content and an executor receipt"
            )
        return self


class FrozenRecognition(Record):
    request_id: RecordId
    source_revision_id: RecordId
    original_digest: Digest
    policy_digest: Digest
    classification: Classification
    pages: tuple[PhysicalPage, ...]
    evidence: tuple[Evidence, ...]
    gaps: tuple[RecognitionGap, ...]
    gate: Gate
    assets: tuple[Asset, ...] = ()
    figures: tuple[FigureInput, ...] = ()

    @model_validator(mode="after")
    def complete_inventory(self):
        from .policy import determine_gate

        if not self.pages or [p.page for p in self.pages] != list(range(1, len(self.pages) + 1)):
            raise ValueError("Recognition requires a complete physical-page inventory")
        ordinals = {p.page for p in self.pages}
        if any(item.page not in ordinals for item in (*self.evidence, *self.gaps, *self.figures)):
            raise ValueError("Evidence cannot invent an original page")
        if len({e.evidence_id for e in self.evidence}) != len(self.evidence):
            raise ValueError("Evidence identities must be unique")
        for gap in self.gaps:
            if gap.status != "not_required":
                continue
            page = self.pages[gap.page - 1]
            if gap.required or gap.kind != "body":
                raise ValueError("A no-body basis applies only to its verified complete scope")
            if gap.basis == "pixel_blank" and (
                gap.region != "page" or page.no_body_basis != "pixel_blank"
            ):
                raise ValueError("A no-body claim requires its original pixel proof")
            if gap.basis == "verified_wordless_figure" and not any(
                f.page == gap.page
                and (f.entire_body if gap.region == "page" else gap.region == f"figure:{f.ordinal}")
                and f.status == "success"
                and f.description is not None
                and f.description.contains_text == "no"
                and not f.has_text_candidate
                and not f.transcription.strip()
                for f in self.figures
            ):
                raise ValueError("A wordless claim requires a successful whole-body observation")
        for page in self.pages:
            if page.required_body and not (
                any(
                    e.page == page.page and e.region == "page" and e.kind != "visual_description"
                    for e in self.evidence
                )
                or any(g.page == page.page and g.kind == "body" for g in self.gaps)
            ):
                raise ValueError("A necessary body range has neither evidence nor a gap")
        if determine_gate(self.classification, self.evidence, self.gaps) != self.gate:
            raise ValueError("Frozen gate disagrees with necessary body coverage")
        return self


class PreparedRecognition(Record):
    request_id: RecordId
    manifest_digest: Digest
    gate: Gate


class DocumentProjection(Record):
    text: str
    pages: tuple[str, ...]
    evidence: tuple[Evidence, ...]
    gate: Gate
