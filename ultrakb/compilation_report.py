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
    DEFAULT_ALLOW_PARTIAL_PUBLISH,
    DEFAULT_ENABLE_LLM_LINK_DISAMBIGUATION,
    DEFAULT_VALIDATION_MODE,
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationMode,
    ValidationPolicy,
    ValidationSeverity,
    parse_validation_mode,
)


def _resolve_policy_flags(
    policy: ValidationPolicy | ValidationMode | str | None,
    *,
    allow_partial_publish: bool | None = None,
    enable_llm_link_disambiguation: bool | None = None,
    fallback: CompileReport | None = None,
) -> tuple[ValidationMode, bool, bool]:
    if isinstance(policy, ValidationPolicy):
        mode = policy.mode
        base_partial = policy.allow_partial_publish
        base_disambig = policy.enable_llm_link_disambiguation
    elif policy is not None:
        mode = parse_validation_mode(policy)
        defaults = ValidationPolicy.for_mode(mode)
        base_partial = defaults.allow_partial_publish
        base_disambig = defaults.enable_llm_link_disambiguation
    elif fallback is not None:
        mode = fallback.policy
        base_partial = bool(fallback.allow_partial_publish)
        base_disambig = bool(fallback.enable_llm_link_disambiguation)
    else:
        mode = DEFAULT_VALIDATION_MODE
        base_partial = DEFAULT_ALLOW_PARTIAL_PUBLISH
        base_disambig = DEFAULT_ENABLE_LLM_LINK_DISAMBIGUATION
    return (
        mode,
        base_partial if allow_partial_publish is None else bool(allow_partial_publish),
        base_disambig
        if enable_llm_link_disambiguation is None
        else bool(enable_llm_link_disambiguation),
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
    allow_partial_publish: bool | None = None
    enable_llm_link_disambiguation: bool | None = None

    def __post_init__(self) -> None:
        mode, allow_partial, enable_disambig = _resolve_policy_flags(
            self.policy,
            allow_partial_publish=self.allow_partial_publish,
            enable_llm_link_disambiguation=self.enable_llm_link_disambiguation,
        )
        self.policy = mode
        self.allow_partial_publish = allow_partial
        self.enable_llm_link_disambiguation = enable_disambig

    def blocking_unfinished(self) -> tuple[str, ...]:
        if not self.allow_partial_publish:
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


def active_allow_partial_publish(default: bool | None = None) -> bool:
    report = _ACTIVE.get()
    if report is not None and report.allow_partial_publish is not None:
        return report.allow_partial_publish
    if default is not None:
        return default
    return DEFAULT_ALLOW_PARTIAL_PUBLISH


def active_enable_llm_link_disambiguation(default: bool | None = None) -> bool:
    report = _ACTIVE.get()
    if report is not None and report.enable_llm_link_disambiguation is not None:
        return report.enable_llm_link_disambiguation
    if default is not None:
        return default
    return DEFAULT_ENABLE_LLM_LINK_DISAMBIGUATION


def active_validation_policy(default: ValidationMode = DEFAULT_VALIDATION_MODE) -> ValidationPolicy:
    report = _ACTIVE.get()
    if report is not None:
        return ValidationPolicy(
            mode=report.policy,
            allow_partial_publish=bool(report.allow_partial_publish),
            enable_llm_link_disambiguation=bool(report.enable_llm_link_disambiguation),
        )
    return ValidationPolicy.for_mode(default)


@contextmanager
def collect_compile_report(
    *,
    policy: ValidationPolicy | ValidationMode | str | None = None,
    allow_partial_publish: bool | None = None,
    enable_llm_link_disambiguation: bool | None = None,
) -> Iterator[CompileReport]:
    mode, allow_partial, enable_disambig = _resolve_policy_flags(
        policy,
        allow_partial_publish=allow_partial_publish,
        enable_llm_link_disambiguation=enable_llm_link_disambiguation,
    )
    report = CompileReport(
        policy=mode,
        allow_partial_publish=allow_partial,
        enable_llm_link_disambiguation=enable_disambig,
    )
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
def compilation_attempt(
    *,
    policy: ValidationPolicy | ValidationMode | str | None = None,
    allow_partial_publish: bool | None = None,
    enable_llm_link_disambiguation: bool | None = None,
) -> Iterator[CompileReport]:
    """Isolate an attempt; only its final outcome is merged into the enclosing receipt."""
    parent = _ACTIVE.get()
    mode, allow_partial, enable_disambig = _resolve_policy_flags(
        policy,
        allow_partial_publish=allow_partial_publish,
        enable_llm_link_disambiguation=enable_llm_link_disambiguation,
        fallback=parent,
    )
    with collect_compile_report(
        policy=mode,
        allow_partial_publish=allow_partial,
        enable_llm_link_disambiguation=enable_disambig,
    ) as report:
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
