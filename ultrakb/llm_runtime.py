"""Process-local SDK defaults, installed only by CLI or isolated workers."""

from __future__ import annotations

from typing import Any

_runtime_extra_headers: dict[str, str] = {}


def audit_step_headers(headers: dict[str, str], step: str) -> dict[str, str]:
    """Label calls only for the opt-in loopback import recorder."""
    import os
    from urllib.parse import quote

    if os.environ.get("ULTRAKB_LLM_AUDIT") != "1":
        return headers
    return {**headers, "X-UltraKB-Step": quote(step, safe="")}


def set_extra_headers(headers: dict[str, str]) -> None:
    """Set the process-wide extra headers for LLM requests."""
    global _runtime_extra_headers
    _runtime_extra_headers = dict(headers)


def get_extra_headers() -> dict[str, str]:
    """Return a copy of the process-wide extra headers for LLM requests."""
    return dict(_runtime_extra_headers)


# Process-wide LLM request timeout (seconds), set from config by the CLI and
# read at the call sites via get_timeout(). None = use LiteLLM's default.
_runtime_timeout: float | None = None


def set_timeout(timeout: float | None) -> None:
    """Set the process-wide LLM request timeout in seconds; ``None`` clears it."""
    global _runtime_timeout
    _runtime_timeout = timeout


def get_timeout() -> float | None:
    """Return the process-wide LLM request timeout in seconds, or ``None``."""
    return _runtime_timeout


def get_timeout_extra_args() -> dict[str, float] | None:
    """Timeout as Agents-SDK ``ModelSettings.extra_args`` (it has no ``timeout``
    field), or ``None``. The LiteLLM provider forwards it to the completion call.
    """
    return {"timeout": _runtime_timeout} if _runtime_timeout is not None else None


# Process-wide agent ``parallel_tool_calls`` as ``(value, was_explicit)``, set
# from config by the CLI and read when building agents. ``(None, False)`` = not
# configured, so each agent falls back to its own default (resolve_model_settings).
_runtime_parallel_tool_calls: tuple[bool | None, bool] = (None, False)


def set_parallel_tool_calls(value: bool | None, was_explicit: bool) -> None:
    """Set the process-wide ``parallel_tool_calls`` — see :func:`resolve_parallel_tool_calls`."""
    global _runtime_parallel_tool_calls
    _runtime_parallel_tool_calls = (value, was_explicit)


def get_parallel_tool_calls() -> tuple[bool | None, bool]:
    """Return the process-wide ``parallel_tool_calls`` as ``(value, was_explicit)``."""
    return _runtime_parallel_tool_calls


_PARALLEL_TOOL_CALLS_INCOMPATIBLE_MARKERS = ("bedrock/", "converse")
_UNSET: Any = object()


def default_parallel_tool_calls_for_model(model: str | None = None) -> bool:
    """Return True unless *model* targets a provider known to reject parallel tool calls."""
    if not model:
        return True
    normalized = model.strip().lower()
    return not any(marker in normalized for marker in _PARALLEL_TOOL_CALLS_INCOMPATIBLE_MARKERS)


def resolve_model_settings(
    *,
    default_parallel_tool_calls: bool | None = _UNSET,
    model: str | None = None,
) -> dict[str, Any]:
    """Assemble the agents-SDK ``ModelSettings`` kwargs from the process-wide LLM
    runtime settings — the single place tool-using agent builders wire them in.

    When config didn't explicitly set ``parallel_tool_calls``, defaults to ``True``
    (or ``False`` for providers known to reject parallel tool calls such as Bedrock
    / Converse). Callers may still pass an explicit ``default_parallel_tool_calls``
    override; an explicit config value always wins. Tool-less agents (skill-eval
    graders) skip this and omit the setting.
    """
    value, was_explicit = get_parallel_tool_calls()
    if was_explicit:
        parallel_tool_calls = value
    elif default_parallel_tool_calls is _UNSET:
        parallel_tool_calls = default_parallel_tool_calls_for_model(model)
    else:
        parallel_tool_calls = default_parallel_tool_calls
    return {
        "extra_headers": get_extra_headers() or None,
        "extra_args": get_timeout_extra_args(),
        "parallel_tool_calls": parallel_tool_calls,
    }
