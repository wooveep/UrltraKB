"""Structured compiler quality facts, independent of terminal diagnostics.

Each application call collects its own report. Async model tasks inherit the
collector; unrelated operations cannot mix their facts. Legacy callers retain
their existing return values and diagnostic output.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from typing import Iterator

from ultrakb.ingest_result import IngestResult
from ultrakb.validation_policy import (
    DEFAULT_VALIDATION_MODE,
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationMode,
    ValidationSeverity,
    parse_validation_mode,
)


@dataclass
class CompileReport:
    quality: list[str] = field(default_factory=list)
    unfinished: list[str] = field(default_factory=list)
    checkpoints: list[dict] = field(default_factory=list)
    repairs: int = 0
    diagnostics: list[DiagnosticItem] = field(default_factory=list)
    deferred_pages: list[str] = field(default_factory=list)
    policy: ValidationMode = DEFAULT_VALIDATION_MODE

    def __post_init__(self) -> None:
        self.policy = parse_validation_mode(self.policy)

    def blocking_unfinished(self) -> tuple[str, ...]:
        if self.policy is ValidationMode.STRICT:
            return tuple(dict.fromkeys((*self.unfinished, *self.deferred_pages)))
        return tuple(self.unfinished)

    def require_complete(self) -> None:
        blocking = self.blocking_unfinished()
        if blocking:
            raise CompilationIncomplete(tuple(self.quality), blocking)


@dataclass(frozen=True)
class CompileWork:
    """Mechanical work counts, independent of semantic correctness or budget."""

    stage: str
    completed: int
    pending: int
    in_flight: int = 0
    splits: int = 0
    repairs: int = 0

    def __post_init__(self):
        if (
            not isinstance(self.stage, str)
            or not self.stage
            or any(
                type(value) is not int or value < 0
                for value in (
                    self.completed,
                    self.pending,
                    self.in_flight,
                    self.splits,
                    self.repairs,
                )
            )
        ):
            raise ValueError("Invalid compilation work progress")


def report_compile_work(
    stage: str, *, completed: int, pending: int, in_flight=0, splits=0, repairs=0
):
    from ultrakb.llm_usage import active_scope

    work = CompileWork(stage, completed, pending, in_flight, splits, repairs)
    if (scope := active_scope()) and scope.on_event:
        try:
            scope.on_event({"event": "compile_work", "data": asdict(work)})
        except Exception:
            import logging

            logging.getLogger(__name__).warning(
                "Compilation work progress delivery failed", exc_info=True
            )


def merge_compile_report(result: IngestResult, report: CompileReport) -> IngestResult:
    """Deliver collected compiler facts without losing existing import diagnostics."""
    return replace(
        result,
        quality=tuple(dict.fromkeys((*result.quality, *report.quality))),
        unfinished=tuple(dict.fromkeys((*result.unfinished, *report.unfinished))),
    )


class CompilationIncomplete(RuntimeError):
    """An exhausted or incomplete compile must not publish or restart the whole pipeline."""

    def __init__(self, quality: tuple[str, ...], unfinished: tuple[str, ...], detail: str = ""):
        self.quality = quality
        self.unfinished = unfinished
        super().__init__(
            "Compilation incomplete: " + ", ".join(unfinished) + (f"; {detail}" if detail else "")
        )


_ACTIVE: ContextVar[CompileReport | None] = ContextVar("ultrakb_compile_report", default=None)


def active_compile_report() -> CompileReport | None:
    return _ACTIVE.get()


def active_validation_mode(default: ValidationMode = DEFAULT_VALIDATION_MODE) -> ValidationMode:
    report = _ACTIVE.get()
    return report.policy if report is not None else default


@contextmanager
def collect_compile_report(
    *, policy: ValidationMode | str | None = None
) -> Iterator[CompileReport]:
    resolved = parse_validation_mode(policy) if policy is not None else DEFAULT_VALIDATION_MODE
    report = CompileReport(policy=resolved)
    token = _ACTIVE.set(report)
    try:
        yield report
    finally:
        _ACTIVE.reset(token)


def report_compile_issue(code: str, *unfinished: str) -> None:
    report = _ACTIVE.get()
    if report is not None:
        if code not in report.quality:
            report.quality.append(code)
        for stage in unfinished:
            if stage not in report.unfinished:
                report.unfinished.append(stage)


def report_diagnostic(item: DiagnosticItem) -> None:
    """Record a structured three-tier diagnostic on the active compile report."""
    report = _ACTIVE.get()
    if report is not None:
        report.diagnostics.append(item)


def report_deferred_page(
    page_path: str,
    *,
    reason: str | None = None,
    code: str = "page_deferred",
    stage: str = PipelineStage.COMPILING_PAGES.value,
) -> None:
    """Register a single failed derived page without blocking publication in lenient mode."""
    report = _ACTIVE.get()
    if report is not None:
        if page_path not in report.deferred_pages:
            report.deferred_pages.append(page_path)
        if reason is not None:
            report.diagnostics.append(
                DiagnosticItem(
                    code=code,
                    severity=ValidationSeverity.SOFT_WARNING,
                    stage=stage,
                    message=reason,
                    target_path=page_path,
                    recoverable=True,
                    suggested_action=SuggestedAction.RETRY_PAGE.value,
                )
            )


def report_compile_checkpoint(path: str, batch: str, state: str) -> None:
    if report := _ACTIVE.get():
        entry = {"path": path, "batch": batch, "state": state}
        if entry not in report.checkpoints:
            report.checkpoints.append(entry)


def report_compile_repair() -> None:
    if report := _ACTIVE.get():
        report.repairs += 1


def compile_repair_count() -> int:
    report = _ACTIVE.get()
    return report.repairs if report else 0


@contextmanager
def compilation_attempt(*, policy: ValidationMode | str | None = None) -> Iterator[CompileReport]:
    """Isolate an attempt; only its final outcome is merged into the enclosing receipt."""
    parent = _ACTIVE.get()
    resolved = (
        parse_validation_mode(policy)
        if policy is not None
        else (parent.policy if parent is not None else DEFAULT_VALIDATION_MODE)
    )
    with collect_compile_report(policy=resolved) as report:
        try:
            yield report
            report.require_complete()
        except CompilationIncomplete:
            if parent is not None:
                parent.checkpoints.extend(report.checkpoints)
                parent.quality.extend(code for code in report.quality if code not in parent.quality)
                parent.unfinished.extend(
                    stage for stage in report.unfinished if stage not in parent.unfinished
                )
                parent.diagnostics.extend(report.diagnostics)
                parent.deferred_pages.extend(
                    page for page in report.deferred_pages if page not in parent.deferred_pages
                )
            raise
        else:
            if parent is not None:
                parent.checkpoints.extend(report.checkpoints)
                parent.quality.extend(code for code in report.quality if code not in parent.quality)
                parent.diagnostics.extend(report.diagnostics)
                parent.deferred_pages.extend(
                    page for page in report.deferred_pages if page not in parent.deferred_pages
                )
