"""Durable task summaries and per-unit receipts."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ultrakb.agent.token_usage import TokenUsage
from ultrakb.application.pages import Page
from ultrakb.llm_usage_models import validate_receipt
from ultrakb.locks import atomic_write_json
from ultrakb.runtime.requests import UnitRequest

PROTOCOL_VERSION = 1
TERMINAL = frozenset({"completed", "partial", "failed", "stopped", "interrupted", "blocked"})


@dataclass(frozen=True)
class UnitResult:
    status: str
    resources: tuple[str, ...] = ()
    error: str | None = None
    session_id: str | None = None
    turn_count: int = 0
    output: str = field(default="", repr=False)
    quality: tuple[str, ...] = ()
    halt: bool = False
    output_state: str = "none"
    revision: str | None = None
    page: Page | None = field(default=None, repr=False)
    changes: tuple[str, ...] = ()
    unfinished: tuple[str, ...] = ()
    usage: dict[str, int | None] | None = None
    model_usage: dict | None = None
    context: dict | None = None
    quality_known: bool | None = None
    answer_outcome: str | None = None
    import_units: tuple = ()
    removal_items: tuple = ()
    generation: dict | None = None
    source_id: str | None = None

    def __post_init__(self) -> None:
        from ultrakb.application.batch_removal import BatchRemovalItem
        from ultrakb.ingest_result import ImportUnitOutcome

        if self.generation is not None:
            from ultrakb.application.generation_results import GenerationReceipt

            GenerationReceipt.model_validate(self.generation)

        if not isinstance(self.removal_items, tuple) or not all(
            isinstance(item, BatchRemovalItem) for item in self.removal_items
        ):
            raise ValueError("Invalid removal results")

        if not isinstance(self.import_units, tuple) or not all(
            isinstance(unit, ImportUnitOutcome) for unit in self.import_units
        ):
            raise ValueError("Invalid import unit outcomes")
        if self.answer_outcome not in {
            None,
            "answered",
            "partial",
            "insufficient_evidence",
            "evidence_rejected",
        }:
            raise ValueError("Invalid answer outcome")
        validate_receipt(self.model_usage)
        if self.quality_known is not None and type(self.quality_known) is not bool:
            raise ValueError("Invalid compilation quality observation")
        if self.usage is not None:
            TokenUsage.from_dict(self.usage)
        if self.status not in {"completed", "skipped", "failed", "stopped", "blocked", "partial"}:
            raise ValueError("Invalid unit status")
        if self.output_state not in {"none", "available", "unavailable"}:
            raise ValueError("Invalid output availability")
        if not isinstance(self.resources, tuple) or not all(
            isinstance(p, str) for p in self.resources
        ):
            raise ValueError("Invalid resource references")
        if not isinstance(self.quality, tuple) or not all(isinstance(p, str) for p in self.quality):
            raise ValueError("Invalid quality notes")
        for values in (self.changes, self.unfinished):
            if not isinstance(values, tuple) or not all(isinstance(p, str) for p in values):
                raise ValueError("Invalid result facts")
        if type(self.turn_count) is not int or self.turn_count < 0 or type(self.halt) is not bool:
            raise ValueError("Invalid unit counts or halt flag")
        if any(
            value is not None and not isinstance(value, str)
            for value in (self.error, self.session_id, self.revision, self.source_id)
        ):
            raise ValueError("Invalid unit details")
        if not isinstance(self.output, str):
            raise ValueError("Invalid temporary output")
        if self.page is not None and not isinstance(self.page, Page):
            raise ValueError("Invalid saved page")

    def summary(self) -> dict[str, Any]:
        value = asdict(self)
        value.pop("output")
        value.pop("page")
        if self.output_state == "available":
            value["output_state"] = "unavailable"
        return value

    @classmethod
    def from_summary(cls, value: dict[str, Any]) -> UnitResult:
        from pydantic import TypeAdapter

        from ultrakb.application.batch_removal import BatchRemovalItem
        from ultrakb.ingest_result import ImportUnitOutcome

        if any(not isinstance(value.get(key, []), list) for key in ("changes", "unfinished")):
            raise ValueError("Invalid result facts")
        if not isinstance(value.get("resources", []), list) or not isinstance(
            value.get("quality", []), list
        ):
            raise ValueError("Invalid result lists")
        return cls(
            status=value["status"],
            resources=tuple(value.get("resources", ())),
            error=value.get("error"),
            session_id=value.get("session_id"),
            turn_count=value.get("turn_count", 0),
            quality=tuple(value.get("quality", ())),
            halt=value.get("halt", False),
            output_state=value.get("output_state", "none"),
            revision=value.get("revision"),
            changes=tuple(value.get("changes", ())),
            unfinished=tuple(value.get("unfinished", ())),
            usage=value.get("usage"),
            model_usage=value.get("model_usage"),
            context=value.get("context"),
            generation=value.get("generation"),
            source_id=value.get("source_id"),
            quality_known=value.get("quality_known"),
            answer_outcome=value.get("answer_outcome"),
            import_units=TypeAdapter(tuple[ImportUnitOutcome, ...]).validate_python(
                value.get("import_units", [])
            ),
            removal_items=TypeAdapter(tuple[BatchRemovalItem, ...]).validate_python(
                value.get("removal_items", [])
            ),
        )


@dataclass(frozen=True)
class TaskExclusion:
    kind: str
    identifier: str
    name: str
    reason: str

    def __post_init__(self):
        if self.kind not in {"source", "legacy"} or any(
            not isinstance(value, str) or not value
            for value in (self.identifier, self.name, self.reason)
        ):
            raise ValueError("Invalid excluded document")


@dataclass(frozen=True)
class PendingStop:
    job_id: str
    dispatch_id: str
    generation: str | None
    view_id: str | None

    def __post_init__(self):
        from pydantic import TypeAdapter

        from ultrakb.source_records import RecordId, ViewId

        TypeAdapter(RecordId).validate_python(self.job_id)
        TypeAdapter(RecordId).validate_python(self.dispatch_id)
        if self.view_id is not None:
            TypeAdapter(ViewId).validate_python(self.view_id)
        if self.generation is not None and (
            not isinstance(self.generation, str) or not 1 <= len(self.generation) <= 256
        ):
            raise ValueError("Invalid pending-stop generation")


@dataclass(frozen=True)
class TaskView:
    id: str
    kb_dir: str
    operation: str
    state: str
    stage: str
    total: int
    results: tuple[UnitResult, ...]
    stop_requested: bool
    processes_reaped: bool
    started_at: str | None = None
    error: str | None = None
    text: str = field(default="", repr=False)
    text_truncated: bool = False
    retry_of: str | None = None
    usage: dict[str, int | None] | None = None
    model_usage: dict | None = None
    activities: tuple[dict, ...] = ()
    completed_stages: tuple[str, ...] = ()
    source_count: int = 0
    unit_count: int = 0
    not_applicable: tuple[TaskExclusion, ...] = ()
    current_source: str | None = None
    compile_work: dict | None = None
    pending_stops: tuple[PendingStop, ...] = ()
    queued_retry_recoverable: bool = False
    kb: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.pending_stops, tuple) or not all(
            isinstance(item, PendingStop) for item in self.pending_stops
        ):
            raise ValueError("Invalid unconfirmed stop controls")
        if self.compile_work is not None:
            from ultrakb.compilation_report import CompileWork

            CompileWork(**self.compile_work)
        if not isinstance(self.not_applicable, tuple) or not all(
            isinstance(item, TaskExclusion) for item in self.not_applicable
        ):
            raise ValueError("Invalid reviewed exclusions")
        if self.current_source is not None and not isinstance(self.current_source, str):
            raise ValueError("Invalid current source")
        if self.kb is not None and not isinstance(self.kb, str):
            raise ValueError("Invalid knowledge-base name")
        if any(type(n) is not int or n < 0 for n in (self.source_count, self.unit_count)):
            raise ValueError("Invalid reading counts")
        validate_receipt(self.model_usage)
        if self.usage is not None:
            TokenUsage.from_dict(self.usage)
        if not re.fullmatch(r"[0-9a-f]{32}", self.id):
            raise ValueError("Invalid task identity")
        if self.retry_of is not None and not re.fullmatch(r"[0-9a-f]{32}", self.retry_of):
            raise ValueError("Invalid retry task identity")
        if not all(isinstance(v, str) for v in (self.kb_dir, self.operation, self.stage)):
            raise ValueError("Invalid task description")
        if self.state not in TERMINAL | {"queued", "waiting", "running", "stopping"}:
            raise ValueError("Invalid task state")
        if type(self.total) is not int or self.total < len(self.results) or self.total < 1:
            raise ValueError("Invalid task count")
        if any(
            type(v) is not bool
            for v in (
                self.stop_requested,
                self.processes_reaped,
                self.text_truncated,
                self.queued_retry_recoverable,
            )
        ):
            raise ValueError("Invalid task flags")
        if any(v is not None and not isinstance(v, str) for v in (self.started_at, self.error)):
            raise ValueError("Invalid task details")

    @property
    def succeeded(self) -> int:
        return sum(result.status == "completed" for result in self.results)

    @property
    def skipped(self) -> int:
        return sum(result.status == "skipped" for result in self.results)

    @property
    def failed(self) -> int:
        return sum(result.status == "failed" for result in self.results)

    @property
    def unfinished(self) -> int:
        return self.total - self.succeeded - self.skipped - self.failed

    def summary(self) -> dict[str, Any]:
        value = asdict(self)
        value.pop("text")
        value["results"] = [result.summary() for result in self.results]
        return value

    @classmethod
    def from_summary(cls, value: dict[str, Any]) -> TaskView:
        value = dict(value)
        value["results"] = tuple(UnitResult.from_summary(row) for row in value["results"])
        value["activities"] = ()  # Restored summaries never claim a live activity.
        value["completed_stages"] = tuple(value.get("completed_stages", ()))
        value["pending_stops"] = tuple(PendingStop(**row) for row in value.get("pending_stops", ()))
        value["not_applicable"] = tuple(
            TaskExclusion(**row) for row in value.get("not_applicable", ())
        )
        if value["state"] not in TERMINAL:
            value.update(state="interrupted", stage="interrupted", error="Previous run interrupted")
        return cls(**value)


@dataclass(frozen=True)
class UnitIdentity:
    task_id: str
    unit_id: str
    kb_dir: str
    request_hash: str
    version: int = PROTOCOL_VERSION
    generation: str | None = None

    def __post_init__(self) -> None:
        if self.version != PROTOCOL_VERSION or not re.fullmatch(r"[0-9a-f]{32}", self.task_id):
            raise ValueError("Invalid protocol identity")
        if not re.fullmatch(r"\d{1,5}", self.unit_id) or not re.fullmatch(
            r"[0-9a-f]{64}", self.request_hash
        ):
            raise ValueError("Invalid execution identity")
        if not isinstance(self.kb_dir, str) or not Path(self.kb_dir).is_absolute():
            raise ValueError("Invalid knowledge-base identity")
        if self.generation is not None and (
            not isinstance(self.generation, str) or not self.generation
        ):
            raise ValueError("Invalid knowledge-base generation")

    @classmethod
    def create(
        cls,
        task_id: str,
        index: int,
        kb_dir: str,
        request: UnitRequest,
        *,
        generation: str | None = None,
    ) -> UnitIdentity:
        from pydantic import TypeAdapter

        payload = json.dumps(
            TypeAdapter(type(request)).dump_python(request, mode="json"),
            sort_keys=True,
            ensure_ascii=False,
        )
        digest = hashlib.sha256((type(request).__name__ + payload).encode()).hexdigest()
        return cls(task_id, str(index), kb_dir, digest, generation=generation)


def save_receipt(directory: Path, identity: UnitIdentity, result: UnitResult) -> None:
    atomic_write_json(
        directory / identity.task_id / f"{identity.unit_id}.json",
        {"identity": asdict(identity), "result": result.summary()},
    )


def read_receipt(directory: Path, identity: UnitIdentity) -> UnitResult | None:
    try:
        value = json.loads((directory / identity.task_id / f"{identity.unit_id}.json").read_text())
        if UnitIdentity(**value["identity"]) != identity:
            return None
        return UnitResult.from_summary(value["result"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
