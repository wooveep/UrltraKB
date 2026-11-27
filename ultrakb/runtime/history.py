"""Durable task history helpers for usage and exact queued page retries."""

from dataclasses import replace
from pathlib import Path

from pydantic import TypeAdapter

from ultrakb.application.task_usage import task_usage_receipt
from ultrakb.runtime.records import TaskView, UnitIdentity
from ultrakb.runtime.requests import RetrySource, UnitRequest


def with_retained_usage(view, results):
    try:
        usage = task_usage_receipt(
            Path(view.kb_dir),
            view.id,
            receipts=[result.model_usage for result in results if result.model_usage],
        )
    except Exception:
        unavailable = "Retained task details are unavailable; showing cached status"
        return replace(view, error="\n".join(filter(None, (view.error, unavailable))))
    return replace(view, model_usage=usage or view.model_usage)


def retained_page_retries(requests: tuple[UnitRequest, ...]) -> tuple[RetrySource, ...]:
    """Keep only exact selections with source and unit revision bindings."""
    selected = tuple(
        request
        for request in requests
        if isinstance(request, RetrySource) and request.deferred_unit_revisions
    )
    return selected if len(selected) == len(requests) else ()


def restore_page_retries(
    value: object, view: TaskView, identities: tuple[UnitIdentity, ...]
) -> tuple[RetrySource, ...]:
    if value is None:
        return ()
    try:
        requests = TypeAdapter(tuple[RetrySource, ...]).validate_python(value)
        if len(requests) != view.total or not retained_page_retries(requests):
            return ()
        expected = tuple(
            UnitIdentity.create(
                view.id, index, view.kb_dir, request, generation=identity.generation
            )
            for index, (request, identity) in enumerate(zip(requests, identities, strict=True))
        )
    except (ValueError, TypeError):
        return ()
    return requests if expected == identities else ()
