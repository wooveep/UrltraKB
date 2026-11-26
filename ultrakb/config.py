"""Core UltraKB configuration loading, resolution, and credential bundling."""

from __future__ import annotations

import contextlib
import logging
import math
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

import yaml

from ultrakb.config_registry import (
    DEFAULT_PARSER_PROVIDER as DEFAULT_PARSER_PROVIDER,
)
from ultrakb.config_registry import (
    DEFAULT_VALIDATION_MODE_NAME as DEFAULT_VALIDATION_MODE_NAME,
)
from ultrakb.config_registry import (
    KB_NAME_RE as KB_NAME_RE,
)
from ultrakb.config_registry import (
    SUPPORTED_PARSER_PROVIDERS as SUPPORTED_PARSER_PROVIDERS,
)
from ultrakb.config_registry import (
    _is_kb_dir as _is_kb_dir,
)
from ultrakb.config_registry import (
    _root_child_names as _root_child_names,
)
from ultrakb.config_registry import (
    default_kb_root_dir as default_kb_root_dir,
)
from ultrakb.config_registry import (
    kb_root_dir as kb_root_dir,
)
from ultrakb.config_registry import (
    register_kb as register_kb,
)
from ultrakb.config_registry import (
    register_kb_alias as register_kb_alias,
)
from ultrakb.config_registry import (
    registered_kbs as registered_kbs,
)
from ultrakb.config_registry import (
    resolve_init_kb_dir as resolve_init_kb_dir,
)
from ultrakb.config_registry import (
    resolve_kb_alias as resolve_kb_alias,
)
from ultrakb.config_registry import (
    resolve_parser_configs as resolve_parser_configs,
)
from ultrakb.config_registry import (
    resolve_parser_provider as resolve_parser_provider,
)
from ultrakb.config_registry import (
    resolve_validation_mode as resolve_validation_mode,
)
from ultrakb.config_registry import (
    resolve_validation_policy as resolve_validation_policy,
)
from ultrakb.config_registry import (
    update_parser_settings as update_parser_settings,
)
from ultrakb.config_registry import (
    update_validation_mode as update_validation_mode,
)
from ultrakb.config_registry import (
    validate_kb_name as validate_kb_name,
)
from ultrakb.config_validation import validate_runtime_config as validate_runtime_config
from ultrakb.llm_runtime import (
    get_extra_headers as get_extra_headers,
)
from ultrakb.llm_runtime import (
    get_parallel_tool_calls as get_parallel_tool_calls,
)
from ultrakb.llm_runtime import (
    get_timeout as get_timeout,
)
from ultrakb.llm_runtime import (
    get_timeout_extra_args as get_timeout_extra_args,
)
from ultrakb.llm_runtime import (
    resolve_model_settings as resolve_model_settings,
)
from ultrakb.llm_runtime import (
    set_extra_headers as set_extra_headers,
)
from ultrakb.llm_runtime import (
    set_parallel_tool_calls as set_parallel_tool_calls,
)
from ultrakb.llm_runtime import (
    set_timeout as set_timeout,
)
from ultrakb.locks import atomic_write_text

logger = logging.getLogger(__name__)

# Default entity-type vocabulary. Overridable globally / per-KB via the optional
# ``entity_types:`` config key (see ``resolve_entity_types``).
DEFAULT_ENTITY_TYPES: tuple[str, ...] = (
    "person",
    "organization",
    "place",
    "product",
    "work",
    "event",
    "other",
)

DEFAULT_CONFIG: dict[str, Any] = {
    "ocr": {},
    "vision": {},
    "extraction_budget": {},
    "download_remote_assets": False,
    "office_runtime_path": None,
    "office_timeout_seconds": 120,
    "model": "gpt-5.4",
    "index_model": None,
    "index_reasoning_effort": None,
    "compile_profile": "standard",
    "compile_concurrency": 6,
    "document_summary_concurrency": 4,
    "model_policy": None,
    "language": "en",
    "answer_style": "natural",
    "answer_temperature": None,
    "answer_reasoning_effort": None,
    "pageindex_threshold": 11,  # Compatibility projection; only explicit legacy values are policy.
    "pdf_short_max_pages": 10,
    "entity_types": list(DEFAULT_ENTITY_TYPES),
    "validation_mode": DEFAULT_VALIDATION_MODE_NAME,
    "parser_provider": DEFAULT_PARSER_PROVIDER,
    "parser_providers": {},
}


def default_config_dir() -> Path:
    """Resolve the OS-standard UltraKB config directory without creating it."""
    override = os.environ.get("ULTRAKB_CONFIG_DIR")
    if override and override.strip():
        return Path(override).expanduser().resolve()
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "UltraKB"
    elif sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = (
            Path(appdata) / "UltraKB"
            if appdata and appdata.strip()
            else Path.home() / "AppData" / "Roaming" / "UltraKB"
        )
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME")
        base = (Path(xdg) if xdg and xdg.strip() else Path.home() / ".config") / "ultrakb"
    return base.expanduser().resolve()


def state_dir() -> Path:
    """Resolve the OS-standard UltraKB state directory without creating it."""
    override = os.environ.get("ULTRAKB_STATE_DIR")
    if override and override.strip():
        return Path(override).expanduser().resolve()
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "UltraKB"
    elif sys.platform == "win32":
        local_appdata = os.environ.get("LOCALAPPDATA")
        base = (
            Path(local_appdata) / "UltraKB"
            if local_appdata and local_appdata.strip()
            else Path.home() / "AppData" / "Local" / "UltraKB"
        )
    else:
        xdg = os.environ.get("XDG_STATE_HOME")
        base = (Path(xdg) if xdg and xdg.strip() else Path.home() / ".local" / "state") / "ultrakb"
    return base.expanduser().resolve()


def cache_dir() -> Path:
    """Resolve the OS-standard UltraKB cache directory without creating it."""
    override = os.environ.get("ULTRAKB_CACHE_DIR")
    if override and override.strip():
        return Path(override).expanduser().resolve()
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches" / "UltraKB"
    elif sys.platform == "win32":
        local_appdata = os.environ.get("LOCALAPPDATA")
        base = (
            Path(local_appdata) / "UltraKB" / "Cache"
            if local_appdata and local_appdata.strip()
            else Path.home() / "AppData" / "Local" / "UltraKB" / "Cache"
        )
    else:
        xdg = os.environ.get("XDG_CACHE_HOME")
        base = (Path(xdg) if xdg and xdg.strip() else Path.home() / ".cache") / "ultrakb"
    return base.expanduser().resolve()


def runtime_dir() -> Path:
    """Resolve the UltraKB runtime state directory (separated from config)."""
    return (state_dir() / "runtime").resolve()


GLOBAL_CONFIG_DIR = default_config_dir()
GLOBAL_CONFIG_PATH = GLOBAL_CONFIG_DIR / "global.yaml"
GLOBAL_CONFIG_LOCK_PATH = GLOBAL_CONFIG_DIR / "global.lock"


def _has_global_config_recovery_state(root: Path | None = None) -> bool:
    """Whether ``root`` contains pending mutation journals or a repair marker."""
    base = root if root is not None else GLOBAL_CONFIG_DIR
    return (base / ".ultrakb" / "needs-repair.json").exists() or (
        base / ".ultrakb" / "journal"
    ).is_dir()


@contextlib.contextmanager
def _with_global_config_lock(*, recover: bool = True, **wait_options: Any) -> Iterator[None]:
    if not recover and not GLOBAL_CONFIG_DIR.exists():
        cancelled = wait_options.get("cancelled")
        if cancelled and cancelled():
            from ultrakb.locks import LockCancelled

            raise LockCancelled("Stopped before reading shared settings")
        yield
        return

    from ultrakb.locks import LockCancelled, file_write_lock
    from ultrakb.mutation import recover_pending_journals

    with file_write_lock(GLOBAL_CONFIG_DIR / "global.lock", **wait_options) as first:
        if first and recover:
            for message in recover_pending_journals(GLOBAL_CONFIG_DIR):
                logger.warning(message)
        cancelled = wait_options.get("cancelled")
        if cancelled and cancelled():
            raise LockCancelled("Stopped after recovering shared settings")
        yield


def _atomic_yaml_dump(path: Path, config: dict[str, Any]) -> None:
    atomic_write_text(
        path,
        yaml.safe_dump(config, allow_unicode=True, sort_keys=True),
    )


def _load_global_config_unlocked() -> dict[str, Any]:
    """Load global.yaml, returning ``{}`` when absent, empty, or malformed."""
    if GLOBAL_CONFIG_PATH.exists():
        with GLOBAL_CONFIG_PATH.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
        if isinstance(data, dict):
            return data
    return {}


def resolve_entity_types(config: dict, *, warn: bool = True) -> list[str]:
    """Resolve the effective entity-type list from a loaded config dict."""
    raw = config.get("entity_types")
    if raw is None:
        return list(DEFAULT_ENTITY_TYPES)
    if not isinstance(raw, list):
        if warn:
            logger.warning(
                "config: 'entity_types' must be a list of strings, got %s — "
                "falling back to the default entity types.",
                type(raw).__name__,
            )
        return list(DEFAULT_ENTITY_TYPES)
    cleaned: list[str] = []
    for x in raw:
        if not isinstance(x, str):
            continue
        s = re.sub(r"[^a-z0-9 _-]+", "", x.strip().lower()).strip()
        if s and s not in cleaned:
            cleaned.append(s)
    if not cleaned:
        if warn:
            logger.warning(
                "config: 'entity_types' was present but yielded no usable values — "
                "falling back to the default entity types.",
            )
        return list(DEFAULT_ENTITY_TYPES)
    if "other" not in cleaned:
        cleaned.append("other")
    return cleaned


def resolve_extra_headers(config: dict) -> dict[str, str]:
    """Resolve the optional ``extra_headers:`` config key into a str→str dict."""
    raw = config.get("extra_headers")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        logger.warning(
            "config: 'extra_headers' must be a mapping of header name to "
            "value, got %s — ignoring it.",
            type(raw).__name__,
        )
        return {}
    headers: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key.strip():
            logger.warning(
                "config: skipping 'extra_headers' entry with non-string or empty key: %r",
                key,
            )
            continue
        if value is None or not isinstance(value, (str, int, float, bool)):
            logger.warning(
                "config: skipping 'extra_headers' entry %r with non-scalar value: %r",
                key,
                value,
            )
            continue
        headers[key.strip()] = str(value)
    return headers


def resolve_parallel_tool_calls(config: dict) -> tuple[bool | None, bool]:
    """Resolve the optional ``parallel_tool_calls:`` key to ``(value, was_explicit)``."""
    if "parallel_tool_calls" not in config:
        return None, False
    value = config["parallel_tool_calls"]
    if value is None:
        return None, True
    if isinstance(value, bool):
        return value, True
    logger.warning(
        "config: 'parallel_tool_calls' must be true, false, or null, got %r "
        "— omitting the setting.",
        value,
    )
    return None, True


def resolve_timeout(config: dict) -> float | None:
    """Resolve the optional ``timeout:`` key to a finite positive number of seconds."""
    raw = config.get("timeout")
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        logger.warning(
            "config: 'timeout' must be a positive number of seconds, got %s — ignoring it.",
            type(raw).__name__,
        )
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        logger.warning(
            "config: 'timeout' must be a positive number of seconds, got %r — ignoring it.",
            raw,
        )
        return None
    if not math.isfinite(value) or value <= 0:
        logger.warning(
            "config: 'timeout' must be a finite positive number of seconds, got %s — ignoring it.",
            value,
        )
        return None
    return value


def resolve_concurrency(config: dict) -> int | None:
    """Resolve the optional ``concurrency:`` key for concurrent LLM calls."""
    value = config.get("concurrency")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        logger.warning(
            "config: 'concurrency' must be a positive integer, got %r — ignoring it.",
            value,
        )
        return None
    return value


def resolve_litellm_settings(config: dict) -> dict[str, Any]:
    """Resolve the optional ``litellm:`` mapping of LiteLLM module settings."""
    raw = config.get("litellm")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        logger.warning(
            "config: 'litellm' must be a mapping of LiteLLM settings, got %s — ignoring it.",
            type(raw).__name__,
        )
        return {}
    settings: dict[str, Any] = {}
    for key, value in raw.items():
        if not isinstance(key, str):
            logger.warning("config: skipping 'litellm' entry with non-string key %r.", key)
            continue
        settings[key] = value
    return settings


def resolve_per_request_overrides(
    config: dict[str, Any],
) -> tuple[dict[str, str], float | None, dict[str, Any]]:
    """Resolve extra_headers / timeout / litellm_settings with litellm.* overrides."""
    extra_headers = resolve_extra_headers(config)
    timeout = resolve_timeout(config)
    litellm_settings = resolve_litellm_settings(config)
    if "extra_headers" in litellm_settings:
        extra_headers = resolve_extra_headers(
            {"extra_headers": litellm_settings.pop("extra_headers")}
        )
    if "timeout" in litellm_settings:
        timeout = resolve_timeout({"timeout": litellm_settings.pop("timeout")})
    return extra_headers, timeout, litellm_settings


@dataclass(frozen=True)
class LlmCredentialBundle:
    """Immutable per-request LLM credential + config bundle."""

    api_key: str | None = field(default=None, repr=False)
    base_url: str | None = None
    extra_headers: dict[str, str] = field(default_factory=dict, repr=False)
    timeout: float | None = None
    parallel_tool_calls: bool | None = None
    parallel_tool_calls_explicit: bool = False


def _resolve_active_provider_env(
    global_values: dict[str, Any],
    global_env: dict[str, str | None],
) -> dict[str, str | None] | None:
    """Bind the endpoint and the named profile's own key, including a keyless profile."""
    active_pid = str(global_values.get("active_provider") or "").strip()
    providers = global_values.get("model_providers")
    if not active_pid or not isinstance(providers, dict):
        return None
    profile = providers.get(active_pid)
    if not isinstance(profile, dict):
        return None
    slug = re.sub(r"[^A-Za-z0-9]+", "_", active_pid).strip("_").upper()
    provider_key_name = f"ULTRAKB_PROVIDER_{slug}_API_KEY"
    return {
        "OPENAI_API_BASE": str(profile.get("base_url") or "").strip() or None,
        "LLM_API_KEY": (global_env.get(provider_key_name) or "").strip() or None,
    }


def resolve_connection_credentials(
    kb_dir: Path | None = None,
    *,
    model: str | None = None,
) -> tuple[LlmCredentialBundle, dict[str, str]]:
    """Resolve credentials and their origins with the same precedence everywhere."""
    from dotenv import dotenv_values

    global_env_path = GLOBAL_CONFIG_DIR / ".env"
    needs_global_lock = (
        global_env_path.exists()
        or GLOBAL_CONFIG_PATH.exists()
        or _has_global_config_recovery_state()
    )
    lock_cm = _with_global_config_lock() if needs_global_lock else contextlib.nullcontext()
    with lock_cm:
        kb_env_path = kb_dir / ".env" if kb_dir is not None else None
        kb_env = dotenv_values(kb_env_path) if kb_env_path and kb_env_path.exists() else {}
        global_env = dotenv_values(global_env_path) if global_env_path.exists() else {}
        global_values = _load_global_config_unlocked() if GLOBAL_CONFIG_PATH.exists() else {}
        active = _resolve_active_provider_env(global_values, global_env)
        global_model = str(global_values.get("model") or "").strip()
        if active is not None and (not model or not global_model or model == global_model):
            kb_key, kb_base = kb_env.get("LLM_API_KEY"), kb_env.get("OPENAI_API_BASE")
            profile_base = active["OPENAI_API_BASE"]
            profile_key = active["LLM_API_KEY"]
            if kb_base and kb_base.rstrip("/") != (profile_base or "").rstrip("/"):
                profile_key = None
            return LlmCredentialBundle(
                api_key=kb_key or profile_key,
                base_url=kb_base or profile_base,
            ), {
                "api_key": "kb" if kb_key else "global",
                "openai_api_base": "kb" if kb_base else "global",
            }
        environment = dict(os.environ)
        if active is not None:
            # The flat aliases mirror the active profile. A different KB model
            # can use its own environment, including when dotenv loaded an alias.
            for key in active:
                mirror = global_env.pop(key, None)
                if mirror and environment.get(key) == mirror:
                    environment.pop(key)
        layers = [("kb", kb_env), ("environment", environment), ("global", global_env)]
        values: dict[str, str | None] = {}
        sources: dict[str, str] = {}
        for field_name, key in (
            ("api_key", "LLM_API_KEY"),
            ("openai_api_base", "OPENAI_API_BASE"),
        ):
            origin, value = next(
                ((name, data[key]) for name, data in layers if data.get(key)), ("unset", None)
            )
            values[field_name], sources[field_name] = value, origin
        if not values["api_key"] and model:
            provider = model.split("/", 1)[0].upper() if "/" in model else "OPENAI"
            for key in (provider + "_API_KEY", "OPENAI_API_KEY"):
                origin, value = next(
                    ((name, data[key]) for name, data in layers if data.get(key)), ("unset", None)
                )
                if value:
                    values["api_key"], sources["api_key"] = value, origin
                    break
        return LlmCredentialBundle(
            api_key=values["api_key"], base_url=values["openai_api_base"]
        ), sources


def resolve_credential_bundle(kb_dir: Path) -> LlmCredentialBundle:
    """Build an :class:`LlmCredentialBundle` from a KB's config, purely."""
    from ultrakb.config_state import active_values

    captured = active_values(kb_dir)
    if captured is not None:
        return LlmCredentialBundle(**captured["credentials"])
    model = resolve_effective_config(kb_dir)[0]["model"]
    credentials, _ = resolve_connection_credentials(kb_dir, model=model)

    extra_headers: dict[str, str] = {}
    timeout: float | None = None
    parallel_tool_calls: bool | None = None
    parallel_tool_calls_explicit = False
    config_path = kb_dir / ".ultrakb" / "config.yaml"
    if config_path.exists():
        config = load_config(config_path)
        extra_headers, timeout, _ = resolve_per_request_overrides(config)
        parallel_tool_calls, parallel_tool_calls_explicit = resolve_parallel_tool_calls(config)

    return LlmCredentialBundle(
        api_key=credentials.api_key,
        base_url=credentials.base_url,
        extra_headers=extra_headers,
        timeout=timeout,
        parallel_tool_calls=parallel_tool_calls,
        parallel_tool_calls_explicit=parallel_tool_calls_explicit,
    )


def load_config(config_path: Path) -> dict[str, Any]:
    """Load YAML config from config_path, merged with DEFAULT_CONFIG."""
    from ultrakb.config_state import active_values

    if config_path.name == "config.yaml" and config_path.parent.name == ".ultrakb":
        captured = active_values(config_path.parent.parent)
        if captured is not None:
            return captured["raw"]
    config = dict(DEFAULT_CONFIG)
    if config_path.exists():
        with config_path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        config.update(data)
    return config


def save_config(config_path: Path, config: dict) -> None:
    """Persist config dict to YAML, creating parent directories as needed."""
    _atomic_yaml_dump(config_path, config)


def load_global_config() -> dict[str, Any]:
    """Load global.yaml without creating directories or lock files when absent."""
    if not GLOBAL_CONFIG_PATH.exists() and not _has_global_config_recovery_state():
        return {}
    with _with_global_config_lock():
        return _load_global_config_unlocked()


GLOBAL_SCALAR_KEYS: tuple[str, ...] = (
    "ocr",
    "vision",
    "extraction_budget",
    "office_runtime_path",
    "office_timeout_seconds",
    "download_remote_assets",
    "model",
    "index_model",
    "index_reasoning_effort",
    "compile_profile",
    "compile_concurrency",
    "document_summary_concurrency",
    "model_policy",
    "language",
    "answer_style",
    "answer_temperature",
    "answer_reasoning_effort",
    "pageindex_threshold",
    "pdf_short_max_pages",
    "model_capacity",
    "entity_types",
)

_EXTENDED_INHERITED_KEYS: tuple[str, ...] = ("validation_mode", "parser_provider")


def resolve_effective_config(kb_dir: Path) -> tuple[dict[str, Any], dict[str, str]]:
    """Layer DEFAULT_CONFIG -> global.yaml (whitelisted scalars) -> KB config.yaml."""
    from ultrakb.config_state import active_values

    captured = active_values(kb_dir)
    if captured is not None:
        return captured["effective"], captured["sources"]
    effective: dict[str, Any] = dict(DEFAULT_CONFIG)
    effective["parser_providers"] = {}
    sources: dict[str, str] = {key: "default" for key in GLOBAL_SCALAR_KEYS}

    global_config = load_global_config()
    for key in GLOBAL_SCALAR_KEYS:
        value = global_config.get(key)
        if value is not None:
            effective[key] = value
            sources[key] = "global"
    for key in _EXTENDED_INHERITED_KEYS:
        value = global_config.get(key)
        if value is not None:
            effective[key] = value
    if isinstance(global_config.get("parser_providers"), dict):
        effective["parser_providers"] = {
            pid: dict(entry) if isinstance(entry, dict) else entry
            for pid, entry in global_config["parser_providers"].items()
        }
    if isinstance(global_config.get("validation_policy"), dict):
        effective["validation_policy"] = dict(global_config["validation_policy"])

    kb_path = kb_dir / ".ultrakb" / "config.yaml"
    kb_config: dict[str, Any] = {}
    if kb_path.exists():
        with kb_path.open("r", encoding="utf-8") as fh:
            kb_config = yaml.safe_load(fh) or {}
        if not isinstance(kb_config, dict):
            kb_config = {}
        for key, value in kb_config.items():
            if key in GLOBAL_SCALAR_KEYS and (value is None or value == []):
                continue
            if key in _EXTENDED_INHERITED_KEYS and value is None:
                continue
            if key == "parser_providers" and isinstance(value, dict):
                merged = dict(effective["parser_providers"])
                for pid, entry in value.items():
                    if isinstance(entry, dict) and isinstance(merged.get(pid), dict):
                        merged[pid] = {**merged[pid], **entry}
                    else:
                        merged[pid] = entry
                effective["parser_providers"] = merged
                continue
            if key == "validation_policy" and isinstance(value, dict):
                existing_vp = effective.get("validation_policy")
                merged_vp = dict(existing_vp) if isinstance(existing_vp, dict) else {}
                merged_vp.update(value)
                effective["validation_policy"] = merged_vp
                continue
            effective[key] = value
            if key in GLOBAL_SCALAR_KEYS:
                sources[key] = "kb"

    effective["validation_mode"] = resolve_validation_mode(effective).value
    effective["parser_provider"] = resolve_parser_provider(effective)

    from ultrakb.processing_policy import resolve_pdf_limit

    limit = resolve_pdf_limit(global_config, kb_config)
    effective["pdf_limit"] = limit.model_dump(mode="json")
    effective["pdf_short_max_pages"] = limit.short_max_pages
    effective["pageindex_threshold"] = limit.compatibility_threshold
    sources["pdf_short_max_pages"] = sources["pageindex_threshold"] = limit.source
    return effective, sources


def save_global_config(config: dict[str, Any]) -> None:
    """Save the global config to ~/.config/ultrakb/global.yaml."""
    with _with_global_config_lock():
        _atomic_yaml_dump(GLOBAL_CONFIG_PATH, config)
