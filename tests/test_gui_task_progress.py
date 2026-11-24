"""Current work stays distinguishable from retained failures in the same batch."""

from ultrakb.runtime.records import TaskView, UnitResult
from ultrakb.runtime.task_status import task_progress


def test_prior_failure_does_not_replace_the_current_compile_stage():
    task = TaskView(
        "a" * 32,
        "/fixture/kb",
        "ImportFile",
        "running",
        "compiling",
        2,
        (UnitResult("failed", error="first-file failure"),),
        False,
        False,
        error="first-file failure",
        current_source="second.md",
    )
    assert task_progress(task) == "编译摘要、概念与实体"


def test_budget_labels_are_counts_and_never_document_completion_ratios():
    from ultrakb.llm_usage import describe_model_usage

    text = "\n".join(describe_model_usage(model_usage_receipt()))
    assert "已发送 271 次" in text
    assert "上限 1000 次" in text
    assert "剩余 729 次" in text
    assert "不代表资料完成进度" in text
    assert "271 / 1000" not in text


def model_usage_receipt():
    """Explicit valid usage snapshot; no model requests are sent."""
    aggregate = {
        "input_total": 100,
        "output_total": 10,
        "total_known": 110,
        "cached_input": 0,
        "reasoning_output": 0,
        "requests": 1,
        "actual_sends": 1,
        "unsent_attempts": 0,
        "send_unknown": 0,
        "unknown_requests": 0,
        "in_flight_requests": 0,
        "unknown_fields": dict.fromkeys(
            ("input_total", "output_total", "cached_input", "reasoning_output"), 0
        ),
        "collection_complete": True,
        "usage_complete": True,
        "request_ids": ["b" * 32],
        "stages": {},
    }
    return {
        "current": aggregate,
        "cumulative": aggregate,
        "execution_ids": ["c" * 32],
        "source_ids": [],
        "ledger": "/fixture/kb/.ultrakb/usage",
        "history_status": "execution_only",
        "model_tasks": [{"task_id": "a" * 32, "actual_sends": 271, "limit": 1000}],
    }
