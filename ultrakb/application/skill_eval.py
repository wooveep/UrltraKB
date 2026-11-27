"""Shared application use case for evaluating compiled skill trigger & body alignment."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from ultrakb.config_state import capture_config
from ultrakb.lifecycle import read_lifecycle
from ultrakb.skill import evaluator as skill_evaluator
from ultrakb.skill import skill_dir as resolve_skill_dir
from ultrakb.skill.evaluator import EVAL_DEFAULT_COUNT, EvalPrompt, EvalResult

from .execution import ExecutionContext


@dataclass(frozen=True)
class SkillEvalOutcome:
    """Structured result of evaluating a compiled skill."""

    skill_name: str
    skill_dir: Path
    model: str
    result: EvalResult
    eval_set_source: Path | None = None
    loaded_prompt_count: int | None = None
    saved_eval_set_path: Path | None = None

    @property
    def coverage_scored(self) -> int:
        return (
            self.result.trigger_questions
            - len(self.result.coverage_ambiguous)
            - len(self.result.coverage_errors)
        )

    @property
    def all_passed(self) -> bool:
        return (
            not self.result.misses
            and not self.result.coverage_misses
            and not self.result.coverage_ambiguous
            and not self.result.trigger_errors
            and not self.result.coverage_errors
        )


def load_skill_eval_prompts(eval_set_path: Path) -> list[EvalPrompt]:
    """Load an evaluation prompt set from disk."""
    return skill_evaluator.load_eval_set(Path(eval_set_path))


async def evaluate_skill(
    kb_dir: Path,
    name: str,
    *,
    eval_set_path: Path | None = None,
    eval_set: list[EvalPrompt] | None = None,
    count: int = EVAL_DEFAULT_COUNT,
    save_eval: bool = False,
    model: str | None = None,
) -> SkillEvalOutcome:
    """Run trigger-accuracy and body-coverage evaluation for ``name``."""
    root = kb_dir.expanduser().resolve()
    target_dir = resolve_skill_dir(root, name)
    saved_path: Path | None = None
    with read_lifecycle(root):
        if not target_dir.is_dir():
            raise FileNotFoundError(f"Skill '{name}' not found.")
        loaded_prompts = eval_set
        source_path: Path | None = None
        if loaded_prompts is None and eval_set_path is not None:
            source_path = Path(eval_set_path)
            loaded_prompts = skill_evaluator.load_eval_set(source_path)
        loaded_count = len(loaded_prompts) if loaded_prompts is not None else None

        snapshot = capture_config(root, model_override=model) if model is not None else None
        context = ExecutionContext(snapshot=snapshot)
        with context.begin(root):
            assert context.snapshot is not None
            resolved_model = context.snapshot.values()["effective"]["model"]
            result = await skill_evaluator.run_eval(
                target_dir, model=resolved_model, eval_set=loaded_prompts, count=count
            )
            if save_eval and loaded_prompts is None:
                saved_path = skill_evaluator.save_eval_set(root, name, result.prompts)

    return SkillEvalOutcome(
        skill_name=name,
        skill_dir=target_dir,
        model=resolved_model,
        result=result,
        eval_set_source=source_path,
        loaded_prompt_count=loaded_count,
        saved_eval_set_path=saved_path,
    )


def evaluate_skill_sync(
    kb_dir: Path,
    name: str,
    *,
    eval_set_path: Path | None = None,
    eval_set: list[EvalPrompt] | None = None,
    count: int = EVAL_DEFAULT_COUNT,
    save_eval: bool = False,
    model: str | None = None,
) -> SkillEvalOutcome:
    """Synchronous wrapper around :func:`evaluate_skill`."""
    return asyncio.run(
        evaluate_skill(
            kb_dir,
            name,
            eval_set_path=eval_set_path,
            eval_set=eval_set,
            count=count,
            save_eval=save_eval,
            model=model,
        )
    )


def format_skill_eval_lines(outcome: SkillEvalOutcome) -> list[str]:
    """Render a human-readable scorecard without binding to any terminal library."""
    result = outcome.result
    lines = [
        f"\nEval set: {result.total} prompts",
        f"Trigger accuracy: {result.passed}/{result.trigger_scored} "
        f"({result.pass_rate * 100:.0f}%)  "
        f"— does the description fire on the right questions?",
        f"Body coverage:    {result.coverage_passed}/{outcome.coverage_scored} "
        f"({result.coverage_rate * 100:.0f}%)  "
        f"— does SKILL.md actually support what the description promises?",
    ]
    if result.misses:
        lines.append(f"\nTrigger misses ({len(result.misses)}):")
        for miss in result.misses:
            lines.append(f"  - {miss.label} {miss.prompt.question}")
    if result.coverage_misses:
        lines.append(f"\nCoverage gaps ({len(result.coverage_misses)}):")
        for gap in result.coverage_misses:
            tail = f" — {gap.reason}" if gap.reason else ""
            lines.append(f"  - {gap.prompt.question}{tail}")
    if result.coverage_ambiguous:
        lines.append(
            f"\n[WARN] Coverage grader returned unparseable output on "
            f"{len(result.coverage_ambiguous)} prompt(s) — excluded from "
            f"the body-coverage score. Try a more capable model:"
        )
        for amb in result.coverage_ambiguous:
            tail = f" — {amb.reason}" if amb.reason else ""
            lines.append(f"  - {amb.prompt.question}{tail}")
    if result.trigger_errors or result.coverage_errors:
        lines.append(
            f"\n[WARN] {len(result.trigger_errors)} trigger and "
            f"{len(result.coverage_errors)} coverage grader call(s) "
            f"failed and are excluded from the scores above:"
        )
        for err in result.trigger_errors:
            lines.append(f"  - trigger:  {err.prompt.question} — {err.reason}")
        for err in result.coverage_errors:
            lines.append(f"  - coverage: {err.prompt.question} — {err.reason}")
    if outcome.all_passed:
        lines.append("\nAll prompts graded correctly with full body support.")
    if outcome.saved_eval_set_path is not None:
        lines.append(f"\nEval set persisted to {outcome.saved_eval_set_path}")
    return lines


__all__ = [
    "SkillEvalOutcome",
    "evaluate_skill",
    "evaluate_skill_sync",
    "format_skill_eval_lines",
    "load_skill_eval_prompts",
]
