"""Pydantic request and response models for the UltraKB REST API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from ultrakb.api_views import PublishedReadRequest, ViewRequest
from ultrakb.application.generation_results import GenerationReceipt
from ultrakb.application.settings_data import (
    _KB_CONFIG_WRITABLE_KEYS as _KB_CONFIG_WRITABLE_KEYS,
)

# Compatibility names for the existing REST schemas.
from ultrakb.application.settings_data import (
    GlobalConfigPatchRequest as GlobalConfigPatchRequest,
)
from ultrakb.application.settings_data import (
    GlobalConfigResponse as GlobalConfigResponse,
)
from ultrakb.application.settings_data import (
    GlobalConfigValues as GlobalConfigValues,
)
from ultrakb.application.settings_data import (
    KbConfigPatchRequest as KbConfigPatchRequest,
)
from ultrakb.application.settings_data import (
    KbConfigResponse as KbConfigResponse,
)
from ultrakb.ingest_result import ImportUnitOutcome
from ultrakb.storage.database import DatabaseIdentity


class CitationReference(BaseModel):
    """Serialized answer citation reference aligned with ``answer_citations.py``."""

    target: str
    path: str
    kind: Literal["source", "legacy", "reference"] = "reference"
    identity: str
    name: str
    returned: bool = False
    view_id: str = "legacy"
    source_revision_id: str | None = None
    unit_id: str | None = None
    unit_revision_id: str | None = None
    knowledge_revision_id: str | None = None
    stored_path: str | None = None
    stored_root: str | None = None
    digest: str | None = None
    locations: list[dict[str, Any]] = Field(default_factory=list)
    storage_identity: dict[str, str] | None = None
    publication_id: str | None = None
    provenance_storage_identity: dict[str, str] | None = None


def serialize_citations(snapshot: Any) -> list[dict[str, Any]]:
    """Convert an ``answer_citations.py`` snapshot (or list) into wire dicts."""
    if snapshot is None:
        return []
    if isinstance(snapshot, dict):
        raw_refs = snapshot.get("references")
        if not isinstance(raw_refs, list):
            return []
    elif isinstance(snapshot, (list, tuple)):
        raw_refs = list(snapshot)
    else:
        return []
    items: list[dict[str, Any]] = []
    for ref in raw_refs:
        if not isinstance(ref, dict):
            continue
        try:
            items.append(CitationReference.model_validate(ref).model_dump(mode="json"))
        except Exception:
            continue
    return items


def resolve_chat_focus(
    raw_focus: dict[str, Any] | list[Any] | str | None,
) -> tuple[Any, ...]:
    """Normalize structured ``ChatRequest.focus`` into typed ``DocumentIdentity`` tuples."""
    if raw_focus is None:
        return ()
    from ultrakb.application.document_actions import DocumentIdentity

    def _parse_item(item: Any) -> list[DocumentIdentity]:
        if item is None:
            return []
        if isinstance(item, DocumentIdentity):
            return [item]
        if isinstance(item, str):
            cleaned = item.strip()
            if not cleaned:
                return []
            if cleaned.startswith("source:"):
                val = cleaned.removeprefix("source:").strip()
                if not val:
                    raise ValueError("Invalid focus identifier")
                return [DocumentIdentity("source", val)]
            if cleaned.startswith("legacy:"):
                val = cleaned.removeprefix("legacy:").strip()
                if not val:
                    raise ValueError("Invalid focus identifier")
                return [DocumentIdentity("legacy", val)]
            return [DocumentIdentity("source", cleaned)]
        if isinstance(item, list):
            parsed: list[DocumentIdentity] = []
            for child in item:
                parsed.extend(_parse_item(child))
            return parsed
        if isinstance(item, dict):
            if not item:
                return []
            for collection_key in ("documents", "identities"):
                if collection_key in item:
                    collection = item[collection_key]
                    if not isinstance(collection, list):
                        raise ValueError(f"focus.{collection_key} must be a list")
                    parsed_col: list[DocumentIdentity] = []
                    for child in collection:
                        parsed_col.extend(_parse_item(child))
                    return parsed_col
            if "source_ids" in item:
                source_ids = item["source_ids"]
                if not isinstance(source_ids, list):
                    raise ValueError("focus.source_ids must be a list")
                out: list[DocumentIdentity] = []
                for sid in source_ids:
                    if not isinstance(sid, str) or not sid.strip():
                        raise ValueError("focus.source_ids entries must be non-empty strings")
                    out.append(DocumentIdentity("source", sid.strip()))
                return out
            if "kind" in item or "value" in item:
                raw_kind = item.get("kind")
                if raw_kind == "document":
                    sid = item.get("source_id")
                    if isinstance(sid, str) and sid.strip():
                        return [DocumentIdentity("source", sid.strip())]
                    digest = item.get("hash")
                    if isinstance(digest, str) and digest.strip():
                        return [DocumentIdentity("legacy", digest.strip())]
                    fallback = item.get("value") or item.get("id")
                    if isinstance(fallback, str) and fallback.strip():
                        return [DocumentIdentity("source", fallback.strip())]
                    raise ValueError("focus document requires source_id, hash, or id")
                if raw_kind == "wiki":
                    target = item.get("path") or item.get("value") or item.get("id")
                    if not isinstance(target, str) or not target.strip():
                        raise ValueError("focus wiki requires path or id")
                    return []
                kind: Literal["source", "legacy"]
                if raw_kind is None or raw_kind == "source":
                    kind = "source"
                elif raw_kind == "legacy":
                    kind = "legacy"
                else:
                    raise ValueError(f"Unsupported focus kind: {raw_kind!r}")
                value = item.get("value") or item.get("id")
                if not isinstance(value, str) or not value.strip():
                    raise ValueError("focus value must be a non-empty string")
                return [DocumentIdentity(kind, value.strip())]
            if "source_id" in item:
                sid = item["source_id"]
                if not isinstance(sid, str) or not sid.strip():
                    raise ValueError("focus.source_id must be a non-empty string")
                return [DocumentIdentity("source", sid.strip())]
            if "hash" in item:
                digest = item["hash"]
                if not isinstance(digest, str) or not digest.strip():
                    raise ValueError("focus.hash must be a non-empty string")
                return [DocumentIdentity("legacy", digest.strip())]
            raise ValueError("Unsupported focus object shape")
        raise ValueError("focus must be a string, object, or list of document identities")

    return tuple(dict.fromkeys(_parse_item(raw_focus)))


class QueryRequest(ViewRequest):
    kb: str = Field(..., min_length=1)
    question: str = Field(..., min_length=1)
    stream: bool = True
    save: bool = False
    answer_style: Literal["natural", "concise", "audit"] | None = None


class QueryResponse(BaseModel):
    answer: str
    usage: dict[str, int | None] | None = None
    model_usage: dict | None = None
    image_coverage: tuple[dict, ...] = Field(default=(), exclude_if=lambda value: not value)
    saved_path: str | None = None
    citations: list[CitationReference] = Field(default_factory=list)
    answer_outcome: (
        Literal["answered", "partial", "insufficient_evidence", "evidence_rejected"] | None
    ) = Field(default=None, exclude_if=lambda value: value is None)


class ChatRequest(ViewRequest):
    kb: str = Field(..., min_length=1)
    message: str = Field(..., min_length=1)
    session_id: str | None = None
    stream: bool = True
    focus: dict[str, Any] | list[dict[str, Any] | str] | str | None = None
    answer_style: Literal["natural", "concise", "audit"] | None = None


class ChatResponse(BaseModel):
    session_id: str
    answer: str
    turn_count: int
    usage: dict[str, int | None] | None = None
    model_usage: dict | None = None
    image_coverage: tuple[dict, ...] = Field(default=(), exclude_if=lambda value: not value)
    context: dict | None = None
    citations: list[CitationReference] = Field(default_factory=list)
    answer_outcome: (
        Literal["answered", "partial", "insufficient_evidence", "evidence_rejected"] | None
    ) = Field(default=None, exclude_if=lambda value: value is None)


class ChatSessionItem(BaseModel):
    view_id: str = "legacy"
    id: str
    title: str
    turn_count: int
    updated_at: str
    model: str
    version: str = ""
    cursor: str | None = None


class ChatSessionListRequest(ViewRequest):
    kb: str = Field(..., min_length=1)
    limit: int = Field(default=63, ge=1, le=127)
    after: str | None = Field(default=None, max_length=2048)


class ChatSessionListResponse(BaseModel):
    kb: str
    sessions: list[ChatSessionItem]
    next_after: str | None = None


class ChatTraceStep(BaseModel):
    """One persisted step of a chat turn's interleaved trace: a run of
    narration/answer text (``kind="text"``) or one tool call (``kind="tool"``,
    with the raw ``name``/``arguments`` so the frontend applies on restore the
    same read-only whitelist it uses live). Turns recorded before traces
    existed or via the CLI have an empty trace, and the client then falls back
    to the flat ``assistant_texts`` entry."""

    kind: str
    text: str | None = None
    name: str | None = None
    arguments: str | None = None


class ChatSessionLoadResponse(BaseModel):
    session_id: str
    title: str
    turn_count: int
    user_turns: list[str]
    assistant_texts: list[str]
    submission_ids: tuple[str, ...] = ()
    answer_outcomes: list[str | None] = Field(default_factory=list)
    # Parallel to assistant_texts (1:1 by index); an empty inner list means
    # "no trace for this turn — render the flat assistant_texts entry instead".
    assistant_traces: list[list[ChatTraceStep]] = Field(default_factory=list)
    # Parallel to assistant_texts (1:1 by index); serialized answer_citations snapshots.
    citations: list[list[CitationReference]] = Field(default_factory=list)
    version: str
    start_ordinal: int = 0
    older_before: int | None = None
    incomplete: tuple[tuple[int, str], ...] = ()
    next_pending: str | None = None


class ChatSessionLoadRequest(ViewRequest):
    kb: str = Field(..., min_length=1)
    session_id: str = Field(..., min_length=1)
    limit: int = Field(default=63, ge=1, le=128)
    before: int | None = Field(default=None, ge=0)
    pending_after: str | None = Field(default=None, max_length=2048)


class ChatSessionDeleteRequest(ViewRequest):
    kb: str = Field(..., min_length=1)
    session_id: str = Field(..., min_length=1)
    version: str | None = Field(default=None, min_length=1, max_length=256)


class ChatSessionDeleteResponse(BaseModel):
    deleted: bool


class InitRequest(BaseModel):
    kb: str = Field(..., min_length=1)
    model: str | None = None
    api_key: str | None = None
    openai_api_base: str | None = None
    # Optional custom location for the KB: an ABSOLUTE directory (a relative
    # path is a 400). Absent → created under kb_root_dir() / kb. Either way the
    # KB is registered under `kb` so it resolves by name afterwards.
    path: str | None = None
    # When True and `path` already points to a valid v2 KB directory, register
    # and open it instead of raising FileExistsError.
    open_existing: bool = False


class EnvWritten(BaseModel):
    api_key: bool
    openai_api_base: bool


class InitResponse(BaseModel):
    kb: str
    created: bool
    env_written: EnvWritten
    message: str
    upgraded_from: int | None = Field(default=None, exclude_if=lambda value: value is None)


class KbOpenRequest(BaseModel):
    kb: str = Field(..., min_length=1)
    expected_path: str | None = None
    expected_storage_identity: DatabaseIdentity | None = None


class KbOpenResponse(BaseModel):
    kb: str
    schema_version: int
    upgraded_from: int | None = None


class AddFileItem(BaseModel):
    original_name: str
    saved_path: str | None = None
    status: str
    message: str
    source_id: str | None = None
    source_revision_id: str | None = None
    units: tuple[ImportUnitOutcome, ...] = ()
    discovery_pending: int | None = None
    imports_pending: int | None = None
    quality: tuple[str, ...] = ()
    unfinished: tuple[str, ...] = ()
    model_usage: dict | None = None


class AddResponse(BaseModel):
    kb: str
    files: list[AddFileItem]
    added_count: int
    skipped_count: int
    failed_count: int
    blocked_count: int = 0
    partial_count: int = 0
    source_count: int = 0
    unit_counts: dict[str, int] = Field(default_factory=dict)
    discovery_pending_count: int = 0
    imports_pending_count: int = 0
    rejected_count: int = 0
    model_usage: dict | None = None


class KbRequest(PublishedReadRequest):
    kb: str = Field(..., min_length=1)


class LintRequest(ViewRequest):
    kb: str = Field(..., min_length=1)
    fix: bool = False


class DocumentItem(BaseModel):
    removed: bool = False
    contribution_empty: bool = False
    unit_count: int | None = None
    block_count: int | None = None
    tokens: int | None = None
    characters: int | None = None
    target_processing: dict | None = None
    length_class: str | None = None
    execution_mode: str | None = None
    processing: dict | None = None
    validity: str = "current"
    source_generation: int | None = None
    view_id: str = "legacy"
    hash: str
    name: str
    type: str
    display_type: str
    pages: int | None = None
    source_id: str | None = None
    source_revision_id: str | None = None
    status: str | None = None
    message: str | None = None
    units: list[dict] = Field(default_factory=list)
    original_path: str | None = None


class ListResponse(BaseModel):
    publication_id: str | None = None
    documents: list[DocumentItem]
    document_count: int
    summaries: list[str]
    concepts: list[str]
    entities: list[str]
    reports: list[str]


class StatusResponse(BaseModel):
    publication_id: str | None = None
    needs_refresh: dict = Field(default_factory=dict)
    directories: dict[str, int]
    raw_count: int
    total_indexed: int
    last_compile: str | None = None
    last_lint: str | None = None


class LintResponse(BaseModel):
    skipped: bool
    reason: str | None = None
    message: str
    structural_report: str | None = None
    knowledge_report: str | None = None
    report_path: str | None = None
    lint_files_changed: int | None = None
    lint_ghosts_removed: int | None = None
    publication_id: str | None = None
    projection_pending: bool = False
    quality: tuple[str, ...] = ()
    unfinished: tuple[str, ...] = ()


class RemoveRequest(ViewRequest):
    version: str | None = Field(default=None, min_length=1, max_length=256)
    kb: str = Field(..., min_length=1)
    identifier: str = Field(..., min_length=1)
    keep_raw: bool = False
    keep_empty: bool = False
    dry_run: bool = False
    stream: bool = False


class RemoveActionItem(BaseModel):
    tag: str
    target: str


class RemoveResponse(BaseModel):
    version: str | None = None
    publication_id: str | None = None
    projection_pending: bool = False
    retained: tuple[str, ...] = ()
    unfinished: tuple[str, ...] = ()
    status: str
    name: str | None = None
    doc_name: str | None = None
    actions: list[RemoveActionItem] = []
    concepts_deleted: list[str] = []
    entities_deleted: list[str] = []
    lint_files_changed: int | None = None
    lint_ghosts_removed: int | None = None
    pageindex_message: str | None = None
    pageindex_error: str | None = None
    message: str | None = None
    candidates: list[dict[str, str]] = []


class RecompileDocItem(BaseModel):
    name: str | None = None
    doc_name: str | None = None
    type: str
    status: str
    elapsed: float | None = None
    message: str | None = None
    units: list[dict] = []


class RecompileRequest(ViewRequest):
    unit_id: str | None = None
    kb: str = Field(..., min_length=1)
    doc_name: str | None = None
    all_docs: bool = False
    dry_run: bool = False
    refresh_schema: bool = False
    stream: bool = False


class RecompileTargetItem(BaseModel):
    name: str
    doc_name: str
    type: str


class RecompileResponse(BaseModel):
    status: str
    total: int
    recompiled: int
    skipped: int
    blocked: int = 0
    partial: int = 0
    docs: list[RecompileDocItem] = []
    targets: list[RecompileTargetItem] | None = None
    candidates: list[dict[str, str]] | None = None
    message: str | None = None


class DeckRequest(ViewRequest):
    kb: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    intent: str = Field(..., min_length=1)
    stream: bool = True
    replace: bool = False
    version: str | None = None
    skill_name: str | None = None


class DeckResponse(BaseModel):
    name: str
    status: str
    path: str
    generation: GenerationReceipt | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class DeckListResponse(BaseModel):
    decks: list[dict]


class SkillRequest(ViewRequest):
    kb: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    intent: str = Field(..., min_length=1)
    stream: bool = True
    replace: bool = False
    version: str | None = None


class SkillResponse(BaseModel):
    name: str
    status: str
    path: str
    generation: GenerationReceipt | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class SkillListResponse(BaseModel):
    skills: list[dict]


class GraphRequest(PublishedReadRequest):
    kb: str = Field(..., min_length=1)


class GraphResponse(BaseModel):
    publication_id: str | None = None
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]
    types: list[str]


class PageRequest(PublishedReadRequest):
    knowledge_revision_id: str | None = None
    kb: str = Field(..., min_length=1)
    path: str = Field(..., min_length=1)


class PageResponse(BaseModel):
    publication_id: str | None = None
    version: str | None = None
    path: str
    content: str
    validity: str = "current"
    knowledge_revision_id: str | None = None
    source_revision_ids: tuple[str, ...] = ()
    refresh_reasons: tuple[dict, ...] = ()


class DocumentSourceRequest(PublishedReadRequest):
    unit_id: str | None = None
    unit_revision_id: str | None = None
    cells: str | None = None
    part: Literal["body", "notes"] | None = None
    blocks: str | None = None
    chars: str | None = None
    knowledge_revision_id: str | None = None
    pages: str | None = None
    kb: str = Field(..., min_length=1)
    # SHA-256 hash key from /list — the unique document identifier (avoids
    # ambiguity when two documents share a doc_name/filename stem).
    hash: str = Field(..., min_length=1)
    source_revision_id: str | None = None


class DocumentSourceResponse(BaseModel):
    content_state: str = "content"
    recognition: dict | None = Field(default=None, exclude_if=lambda value: value is None)
    images: list[dict] = Field(default_factory=list)
    publication_id: str | None = None
    unit_id: str | None = None
    sheet: dict | None = None
    cell_range: str | None = None
    available_units: list[dict] = Field(default_factory=list)
    part: Literal["body", "notes"] | None = None
    internal_pdf_path: str | None = None
    office: dict | None = None
    cnki: dict | None = None
    resource_policy: dict | None = None
    resources: list[dict] = Field(default_factory=list)
    encoding: dict | None = None
    block_count: int | None = None
    block_range: list[int] | None = None
    tokens: int | None = None
    characters: int | None = None
    char_range: list[int] | None = None
    source_spans: list[list[int]] = Field(default_factory=list)
    origin_locators: list[dict] = Field(default_factory=list)
    normalized_fingerprint: str | None = None
    measurement_fingerprint: str | None = None
    assets: dict[str, str] = Field(default_factory=dict)
    target_processing: dict | None = None
    length_class: str | None = None
    execution_mode: str | None = None
    processing: dict | None = None
    unit_kind: str | None = None
    page_range: list[int] = Field(default_factory=list)
    coverage: str = "unknown"
    units: list[dict] = Field(default_factory=list)
    diagnostics: list[str] = Field(default_factory=list)
    unit_revision_id: str | None = None
    processing_fingerprint: str | None = None
    validity: str = "current"
    view_id: str = "legacy"
    hash: str
    name: str
    doc_name: str
    type: str
    format: str
    content: str
    # Page count for long docs (per-page JSON); None for short (single .md).
    pages: int | None = None
    source_id: str | None = None
    source_revision_id: str | None = None
    target_source_revision_id: str | None = None
    knowledge_revision_id: str | None = None
    original_path: str | None = None
    base_path: str | None = None
    status: str | None = None
    message: str | None = None
    error_type: str | None = None
    original_kind: str | None = None


class PageDeleteRequest(PublishedReadRequest):
    version: str | None = Field(default=None, min_length=1)
    kb: str = Field(..., min_length=1)
    # A '<section>/<name>' wiki-page ref, e.g. "concepts/attention". Only
    # concepts/ and entities/ pages are user-deletable (validated server-side).
    path: str = Field(..., min_length=1)
    # dry_run reports the impacted backlink pages without deleting anything, so
    # the UI can show "these N pages will have their links demoted" + confirm.
    dry_run: bool = False

    @model_validator(mode="after")
    def require_delete_preconditions(self) -> PageDeleteRequest:
        if not self.dry_run and (self.publication_id is None or self.version is None):
            raise ValueError(
                "Deleting a page requires publication_id and version from confirmation"
            )
        return self


class PageDeleteResponse(BaseModel):
    # Identity and hash of the confirmed page before deletion.
    publication_id: str | None = None
    version: str | None = None
    status: str
    target: str
    # Content pages whose inbound [[links]] to the target will be / were demoted
    # to plain text (the deletion's blast radius).
    backlinks: list[str] = []
    files_changed: int | None = None
    ghosts_stripped: int | None = None


class PageLinksRequest(PublishedReadRequest):
    kb: str = Field(..., min_length=1)
    path: str = Field(..., min_length=1)


class PageLinksResponse(BaseModel):
    publication_id: str | None = None
    status: str
    target: str
    outlinks: list[str] = []  # pages this page links to
    backlinks: list[str] = []  # pages that link to this page


class PageEditRequest(ViewRequest):
    publication_id: str = Field(..., min_length=1)
    version: str = Field(..., min_length=1)
    kb: str = Field(..., min_length=1)
    path: str = Field(..., min_length=1)
    # New page BODY. The OKF frontmatter (type/description/sources) is
    # code-managed and preserved server-side; any frontmatter here is dropped.
    content: str


class PageEditResponse(BaseModel):
    publication_id: str | None = None
    version: str | None = None
    status: str
    target: str
    # Dead [[links]] the edit introduced, demoted to plain text on save (so the
    # UI can tell the user which links didn't resolve).
    ghosts_stripped: list[str] = []
    content: str | None = None  # the saved full page (frontmatter + body)


class WatchStartRequest(BaseModel):
    kb: str = Field(..., min_length=1)
    debounce: float = Field(default=2.0, gt=0)


class WatchEventItem(BaseModel):
    ts: float
    event: str
    data: dict[str, Any] = {}


class WatchStatusResponse(BaseModel):
    kb: str
    active: bool
    started_at: float | None = None
    raw_dir: str | None = None
    debounce: float | None = None
    counters: dict[str, int] = {}
    recent_events: list[WatchEventItem] = []


class KbSummaryItem(BaseModel):
    name: str
    # Resolved directory of the KB. Present for every item so a KB registered
    # OUTSIDE kb_root_dir() is addressable/locatable by the UI, not just root
    # children.
    path: str
    storage_identity: DatabaseIdentity | None = None
    document_count: int = 0
    last_compile: str | None = None
    has_raw: bool = False


class KbListResponse(BaseModel):
    root: str
    knowledge_bases: list[KbSummaryItem]


class KbDeleteRequest(BaseModel):
    kb: str = Field(..., min_length=1)
    # Must equal `kb`: a type-the-name confirmation, re-checked server-side so
    # this irreversible delete never fires from a client that skipped the guard.
    confirm_name: str = Field(..., min_length=1)


class KbDeleteResponse(BaseModel):
    deleted: bool
    kb: str
    path: str


class MetaResponse(BaseModel):
    version: str
