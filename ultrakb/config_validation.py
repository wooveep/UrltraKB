"""Validate local execution fields without changing provider passthrough options."""

import math
from pathlib import Path
from typing import Any


def validate_runtime_config(config: dict[str, Any], *, allow_inherited: bool = False) -> None:
    """Validate fields used directly by a local execution before it can start.

    Keep unknown provider options intact and leave the existing tolerant
    resolvers in charge of optional overrides. Errors name fields, never
    credential-bearing values from user configuration.
    """
    validate_model_policy(config)
    from ultrakb.recognition_config import OcrConfig, VisionConfig

    for key, model in (("ocr", OcrConfig), ("vision", VisionConfig)):
        if config.get(key) is not None:
            try:
                model.model_validate(config[key])
            except ValueError:
                raise ValueError(f"Configuration field '{key}' is invalid") from None
    validate_role_generation(config.get("role_generation"))
    if config.get("index_navigation") is not None:
        navigation = config["index_navigation"]
        bounds = {"max_navigation_depth": 32, "max_nodes_per_unit": 32, "max_subtree_attempts": 3}
        if (
            not isinstance(navigation, dict)
            or navigation.keys() - bounds.keys()
            or any(
                type(value) is not int or not 1 <= value <= bounds[key]
                for key, value in navigation.items()
            )
        ):
            raise ValueError("Configuration field 'index_navigation' is invalid")
    if config.get("extraction_budget") is not None:
        from ultrakb.pending.records import ExecutionBudget

        ExecutionBudget.model_validate(config["extraction_budget"])
    runtime = config.get("office_runtime_path")
    if runtime is not None and (not isinstance(runtime, str) or not Path(runtime).is_absolute()):
        raise ValueError("Configuration field 'office_runtime_path' must be an absolute path")
    timeout = config.get("office_timeout_seconds")
    if timeout is not None and (type(timeout) is not int or not 1 <= timeout <= 3600):
        raise ValueError("Configuration field 'office_timeout_seconds' must be between 1 and 3600")
    if (
        config.get("download_remote_assets") is not None
        and type(config["download_remote_assets"]) is not bool
    ):
        raise ValueError("Configuration field 'download_remote_assets' must be a boolean")
    for key in ("model", "language"):
        value = config.get(key)
        if allow_inherited and value is None:
            continue
        if not isinstance(value, str):
            raise ValueError(f"Configuration field '{key}' must be a string")
    for key in ("pageindex_threshold", "pdf_short_max_pages"):
        value = config.get(key)
        if value is None and (allow_inherited or key not in config):
            continue
        if type(value) is not int:
            raise ValueError(f"Configuration field '{key}' must be an integer")
        if key == "pdf_short_max_pages" and value < 0:
            raise ValueError("Configuration field 'pdf_short_max_pages' must be nonnegative")
    if config.get("model_capacity") is not None:
        from ultrakb.processing_policy import ModelCapacity

        try:
            ModelCapacity.model_validate(config["model_capacity"])
        except ValueError:
            raise ValueError("Configuration field 'model_capacity' is invalid") from None
    profile = config.get("compile_profile")
    if profile is not None and profile not in ("standard", "fast"):
        raise ValueError("Configuration field 'compile_profile' must be 'standard' or 'fast'")
    effort = config.get("index_reasoning_effort")
    if effort is not None and effort not in ("default", "low", "none"):
        raise ValueError(
            "Configuration field 'index_reasoning_effort' must be 'default', 'low', or 'none'"
        )
    cc = config.get("compile_concurrency")
    if cc is not None and (type(cc) is not int or not 1 <= cc <= 16):
        raise ValueError("Configuration field 'compile_concurrency' must be between 1 and 16")
    dsc = config.get("document_summary_concurrency")
    if dsc is not None and (type(dsc) is not int or not 1 <= dsc <= 12):
        raise ValueError(
            "Configuration field 'document_summary_concurrency' must be between 1 and 12"
        )
    answer_style = config.get("answer_style")
    if answer_style is not None and answer_style not in ("natural", "concise", "audit"):
        raise ValueError(
            "Configuration field 'answer_style' must be 'natural', 'concise', or 'audit'"
        )
    answer_temp = config.get("answer_temperature")
    if answer_temp is not None and (
        type(answer_temp) not in (int, float)
        or not math.isfinite(answer_temp)
        or not 0.0 <= float(answer_temp) <= 2.0
    ):
        raise ValueError("Configuration field 'answer_temperature' must be between 0.0 and 2.0")
    answer_effort = config.get("answer_reasoning_effort")
    if answer_effort is not None and answer_effort not in (
        "default",
        "none",
        "low",
        "medium",
        "high",
    ):
        raise ValueError(
            "Configuration field 'answer_reasoning_effort' must be "
            "'default', 'none', 'low', 'medium', or 'high'"
        )


def validate_model_policy(config: dict) -> dict:
    """Validate the task configuration without capturing a deadline or credentials."""
    from ultrakb.llm_execution import ModelCallPolicy

    for name in ("index_model", "conversation_model", "retrieval_model"):
        if config.get(name) is not None and (
            not isinstance(config[name], str) or not config[name].strip()
        ):
            raise ValueError(f"Configuration field '{name}' must be nonempty")
    raw = config.get("model_policy")
    allowed = {
        "max_calls",
        "concurrency",
        "retries",
        "backoff",
        "deadline_seconds",
        "retrieval_tokens",
        "retrieval_repair_tokens",
        "retrieval_repairs",
        "compile_reserve_calls",
        "compile_repair_calls",
    }
    if raw is not None and (not isinstance(raw, dict) or raw.keys() - allowed):
        raise ValueError("Configuration field 'model_policy' is invalid")
    options = dict(raw or {})
    seconds = options.pop("deadline_seconds", None)
    if seconds is not None and (
        type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0
    ):
        raise ValueError("model_policy.deadline_seconds must be finite and positive")
    ModelCallPolicy(**options)
    return {**options, "deadline_seconds": seconds}


def validate_role_generation(raw: dict | None) -> dict:
    """Capture opt-in role experiments without silently dropping provider options."""
    from ultrakb.llm_execution import ROLES, ModelRequest

    if raw is None:
        return {}
    if not isinstance(raw, dict) or raw.keys() - ROLES:
        raise ValueError("Configuration field role_generation has unknown roles")
    result = {}
    for role, options in raw.items():
        if not isinstance(options, dict) or options.keys() - {
            "reasoning_effort",
            "max_tokens",
            "temperature",
            "top_p",
        }:
            raise ValueError("Configuration field role_generation has unsupported options")
        if (
            role.endswith("retrieval")
            and "max_tokens" in options
            and options["max_tokens"] not in (1024, 2048, 4096)
        ):
            raise ValueError("role_generation retrieval max_tokens must be 1024, 2048 or 4096")
        try:
            request = ModelRequest(
                [{"role": "user", "content": "validation"}],
                operation=role,
                stage="validation",
                generation_options=options,
            )
        except ValueError as error:
            raise ValueError("Invalid role_generation option") from error
        result[role] = request.payload()["options"]
    return result
