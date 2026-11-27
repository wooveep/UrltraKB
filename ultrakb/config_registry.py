"""KB registry, validation policy, and pluggable parser configuration helpers.

Extracted from :mod:`ultrakb.config` so ``config.py`` stays compact while keeping
all public re-exports backward compatible. Reads ``GLOBAL_CONFIG_DIR`` and
``GLOBAL_CONFIG_PATH`` dynamically through the :mod:`ultrakb.config` module
object so test monkeypatches continue to take effect.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import yaml

from ultrakb.validation_policy import (
    DEFAULT_VALIDATION_MODE,
    ValidationMode,
    ValidationPolicy,
    parse_validation_mode,
)

if TYPE_CHECKING:
    from ultrakb.parsing.contracts import ParserConfig

logger = logging.getLogger(__name__)

# Portable KB names for the REST API: letters (any script, incl. CJK), numbers,
# underscores, hyphens — but NO spaces, dots, or path separators.
KB_NAME_RE = re.compile(r"[\w-]+")

DEFAULT_VALIDATION_MODE_NAME: Final[str] = DEFAULT_VALIDATION_MODE.value
DEFAULT_PARSER_PROVIDER: Final[str] = "builtin_light"
SUPPORTED_PARSER_PROVIDERS: Final[tuple[str, ...]] = (
    "builtin_light",
    "local_libreoffice",
    "rapidocr_local",
    "vlm_ocr",
)

_VLM_ENV_PREFIX = "ULTRAKB_VLM_OCR_"


def _cfg():
    import ultrakb.config as config_module

    return config_module


def register_kb(kb_path: Path) -> None:
    """Register a KB path in the global config's known_kbs list."""
    cfg = _cfg()
    with cfg._with_global_config_lock():
        gc = cfg._load_global_config_unlocked()
        known = gc.get("known_kbs", [])
        resolved = str(kb_path.resolve())
        if resolved not in known:
            known.append(resolved)
            gc["known_kbs"] = known
        gc["default_kb"] = resolved
        cfg._atomic_yaml_dump(cfg.GLOBAL_CONFIG_PATH, gc)


def default_kb_root_dir() -> Path:
    """Return the user-friendly default KB root directory without creating it."""
    return (Path.home() / "Documents" / "UltraKB").expanduser().resolve()


def kb_root_dir() -> Path:
    """Return the root directory for API-addressable KB names.

    Precedence: env ``ULTRAKB_KB_ROOT`` > global.yaml ``kb_root`` > the default
    ``~/Documents/UltraKB``. Never creates the directory on disk.
    """
    cfg = _cfg()
    configured_root = os.environ.get("ULTRAKB_KB_ROOT")
    if configured_root:
        return Path(configured_root).expanduser().resolve()
    global_root = cfg.load_global_config().get("kb_root")
    if isinstance(global_root, str) and global_root.strip():
        return Path(global_root).expanduser().resolve()
    return default_kb_root_dir()


def _is_kb_dir(kb_dir: Path) -> bool:
    """Whether ``kb_dir`` has main storage and its separate execution configuration."""
    return (kb_dir / ".ultrakb/config.yaml").is_file() and (kb_dir / ".ultrakb/kb.sqlite").is_file()


def root_kb_claims_name(kb_dir: Path) -> bool:
    """Reserve the name of a root-level KB even when its storage needs repair."""
    return (kb_dir / ".ultrakb").is_dir()


def _root_child_names() -> set[str]:
    """Directory names of ``kb_root_dir()`` children that look like a KB."""
    root = _cfg().kb_root_dir()
    if not root.is_dir():
        return set()
    return {child.name for child in root.iterdir() if root_kb_claims_name(child)}


def resolve_init_kb_dir(kb_name: str, path: str | None = None) -> Path:
    """Resolve the target directory for a newly-initialized KB."""
    if path is not None:
        candidate = Path(path).expanduser()
        if not candidate.is_absolute():
            raise ValueError("KB path must be an absolute directory")
        return candidate.resolve()
    return (_cfg().kb_root_dir() / kb_name).resolve()


def validate_kb_name(name: str) -> str:
    """Validate and return a portable KB name."""
    normalized = name.strip()
    if not normalized or not KB_NAME_RE.fullmatch(normalized):
        raise ValueError(
            "KB name may contain only letters, numbers, underscores, and hyphens "
            "(no spaces, dots, or path separators)"
        )
    return normalized


def register_kb_alias(name: str, kb_path: Path) -> None:
    """Register a portable KB name alias for a KB path."""
    cfg = _cfg()
    alias = validate_kb_name(name)
    resolved = str(kb_path.resolve())
    with cfg._with_global_config_lock():
        gc = cfg._load_global_config_unlocked()
        known = gc.get("known_kbs", [])
        if resolved not in known:
            known.append(resolved)
            gc["known_kbs"] = known
        aliases = gc.get("kb_aliases", {})
        aliases[alias] = resolved
        gc["kb_aliases"] = aliases
        gc["default_kb"] = resolved
        cfg._atomic_yaml_dump(cfg.GLOBAL_CONFIG_PATH, gc)


def resolve_kb_alias(name: str) -> Path:
    """Resolve a portable KB name to its path, using the unified name→path map."""
    cfg = _cfg()
    alias = validate_kb_name(name)
    root_candidate = (cfg.kb_root_dir() / alias).resolve()
    if root_kb_claims_name(root_candidate):
        return root_candidate
    gc = cfg.load_global_config()
    aliases = gc.get("kb_aliases", {})
    if isinstance(aliases, dict):
        raw = aliases.get(alias)
        if isinstance(raw, str):
            return Path(raw).expanduser().resolve()
    for reg_name, reg_path in cfg.registered_kbs():
        if reg_name == alias:
            return reg_path
    return root_candidate


def registered_kbs() -> list[tuple[str, Path]]:
    """Enumerate registered KBs as UNIQUE ``(name, resolved_path)`` pairs."""
    cfg = _cfg()
    global_config = cfg.load_global_config()
    seen_paths: set[str] = set()
    taken_names: set[str] = set(_root_child_names())
    result: list[tuple[str, Path]] = []
    aliases = global_config.get("kb_aliases", {})
    if isinstance(aliases, dict):
        for name, raw in aliases.items():
            if not isinstance(name, str) or not isinstance(raw, str):
                continue
            resolved = Path(raw).expanduser().resolve()
            if name in taken_names or str(resolved) in seen_paths:
                continue
            taken_names.add(name)
            seen_paths.add(str(resolved))
            result.append((name, resolved))
    known = global_config.get("known_kbs", [])
    if isinstance(known, list):
        for raw in known:
            if not isinstance(raw, str):
                continue
            resolved = Path(raw).expanduser().resolve()
            if str(resolved) in seen_paths:
                continue
            name = resolved.name
            if name in taken_names:
                logger.warning(
                    "config: registered KB %s is hidden — its name %r is already "
                    "claimed by an alias or a root-level KB.",
                    resolved,
                    name,
                )
                continue
            taken_names.add(name)
            seen_paths.add(str(resolved))
            result.append((name, resolved))
    return result


def kb_name_for_path(kb_dir: Path) -> str | None:
    """Return the API name used for this knowledge base, if registered."""
    root = kb_dir.resolve()
    cfg = _cfg()
    if root.parent == cfg.kb_root_dir() and KB_NAME_RE.fullmatch(root.name):
        return root.name
    return next((name for name, path in cfg.registered_kbs() if path == root), None)


# ---------------------------------------------------------------------------
# Release 2.0.0 validation mode & pluggable parser configuration
# ---------------------------------------------------------------------------


def _read_raw_kb_yaml(kb_dir: Path | None) -> dict[str, Any]:
    if kb_dir is None:
        return {}
    kb_path = kb_dir / ".ultrakb" / "config.yaml"
    if not kb_path.exists():
        return {}
    with kb_path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    return data if isinstance(data, dict) else {}


def resolve_validation_mode(config: Mapping[str, Any]) -> ValidationMode:
    """Resolve ``validation_mode`` from a config mapping, defaulting to ``lenient``."""
    raw = config.get("validation_mode")
    if raw is None:
        return DEFAULT_VALIDATION_MODE
    try:
        return parse_validation_mode(raw)
    except ValueError:
        logger.warning(
            "config: invalid 'validation_mode' %r — falling back to %r.",
            raw,
            DEFAULT_VALIDATION_MODE.value,
        )
        return DEFAULT_VALIDATION_MODE


def resolve_validation_policy(kb_dir: Path | None = None) -> tuple[ValidationPolicy, str]:
    """Resolve effective :class:`ValidationPolicy` and its source layer."""
    cfg = _cfg()
    global_cfg = cfg.load_global_config()
    kb_cfg = _read_raw_kb_yaml(kb_dir)

    source = "default"
    raw_mode: Any = None
    if global_cfg.get("validation_mode") is not None:
        raw_mode = global_cfg["validation_mode"]
        source = "global"
    if kb_cfg.get("validation_mode") is not None:
        raw_mode = kb_cfg["validation_mode"]
        source = "kb"

    mode = parse_validation_mode(raw_mode) if raw_mode is not None else DEFAULT_VALIDATION_MODE
    base = ValidationPolicy.for_mode(mode)

    overrides: dict[str, Any] = {}
    for layer in (global_cfg.get("validation_policy"), kb_cfg.get("validation_policy")):
        if isinstance(layer, Mapping):
            for key in (
                "allow_partial_publish",
                "enable_llm_link_disambiguation",
                "conservative_context_window",
                "input_changed_retries",
            ):
                if layer.get(key) is not None:
                    overrides[key] = layer[key]

    policy = ValidationPolicy(
        mode=base.mode,
        allow_partial_publish=bool(
            overrides.get("allow_partial_publish", base.allow_partial_publish)
        ),
        enable_llm_link_disambiguation=bool(
            overrides.get("enable_llm_link_disambiguation", base.enable_llm_link_disambiguation)
        ),
        conservative_context_window=int(
            overrides.get("conservative_context_window", base.conservative_context_window)
        ),
        input_changed_retries=int(
            overrides.get("input_changed_retries", base.input_changed_retries)
        ),
    )
    return policy, source


def update_validation_mode(
    mode: ValidationMode | str | None,
    *,
    kb_dir: Path | None = None,
    allow_partial_publish: bool | None = None,
    enable_llm_link_disambiguation: bool | None = None,
) -> tuple[ValidationPolicy, str]:
    """Persist validation mode globally or for a specific KB."""
    cfg = _cfg()
    resolved_mode = parse_validation_mode(mode) if mode is not None else None
    policy_patch: dict[str, Any] = {}
    if allow_partial_publish is not None:
        policy_patch["allow_partial_publish"] = allow_partial_publish
    if enable_llm_link_disambiguation is not None:
        policy_patch["enable_llm_link_disambiguation"] = enable_llm_link_disambiguation

    if kb_dir is None:
        with cfg._with_global_config_lock():
            gc = cfg._load_global_config_unlocked()
            if resolved_mode is None:
                gc.pop("validation_mode", None)
            else:
                gc["validation_mode"] = resolved_mode.value
            if policy_patch:
                existing = gc.get("validation_policy")
                merged = dict(existing) if isinstance(existing, dict) else {}
                merged.update(policy_patch)
                gc["validation_policy"] = merged
            cfg._atomic_yaml_dump(cfg.GLOBAL_CONFIG_PATH, gc)
    else:
        from ultrakb.locks import file_write_lock

        kb_path = kb_dir / ".ultrakb" / "config.yaml"
        lock_path = kb_dir / ".ultrakb" / ".config.lock"
        with file_write_lock(lock_path):
            raw = _read_raw_kb_yaml(kb_dir)
            if resolved_mode is None:
                raw.pop("validation_mode", None)
            else:
                raw["validation_mode"] = resolved_mode.value
            if policy_patch:
                existing = raw.get("validation_policy")
                merged = dict(existing) if isinstance(existing, dict) else {}
                merged.update(policy_patch)
                raw["validation_policy"] = merged
            cfg.save_config(kb_path, raw)
    return resolve_validation_policy(kb_dir)


def resolve_parser_provider(config: Mapping[str, Any]) -> str:
    """Resolve ``parser_provider`` from config, falling back to ``builtin_light``."""
    raw = config.get("parser_provider")
    if raw is None:
        return DEFAULT_PARSER_PROVIDER
    if isinstance(raw, str):
        cleaned = raw.strip().lower()
        if cleaned in SUPPORTED_PARSER_PROVIDERS:
            return cleaned
    logger.warning(
        "config: invalid 'parser_provider' %r — falling back to %r.",
        raw,
        DEFAULT_PARSER_PROVIDER,
    )
    return DEFAULT_PARSER_PROVIDER


def merge_parser_provider_settings(
    *layers: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Overlay supported provider entries, inheriting when a layer has no mapping."""
    merged: dict[str, dict[str, Any]] = {}
    for layer in layers:
        providers = layer.get("parser_providers")
        if isinstance(providers, Mapping):
            for provider_id in SUPPORTED_PARSER_PROVIDERS:
                entry = providers.get(provider_id)
                if isinstance(entry, Mapping):
                    settings = merged.setdefault(provider_id, {})
                    settings.update(
                        {
                            key: value
                            for key, value in entry.items()
                            if provider_id != "vlm_ocr"
                            or key not in {"api_key", "credential_endpoint"}
                        }
                    )
    return merged


def capture_vlm_credential(kb_dir: Path | None, values: Mapping[str, Any]):
    from dotenv import dotenv_values

    from ultrakb.parsing.external_providers import vlm_completion_url
    from ultrakb.recognition_config import PairedCredential, match_paired_credential

    cfg = _cfg()
    local_env = dotenv_values(kb_dir / ".env") if kb_dir else {}
    global_env = dotenv_values(cfg.GLOBAL_CONFIG_DIR / ".env")
    # CLI startup can copy dotenv values to os.environ. Keep those values at
    # their file layer so a key and endpoint from different files cannot pair.
    process = {
        name: value
        for name, value in os.environ.items()
        if name.startswith(_VLM_ENV_PREFIX)
        and value not in (local_env.get(name), global_env.get(name))
    }
    env_layers = (("kb_env", local_env), ("environment", process), ("global_env", global_env))
    endpoint_var = _VLM_ENV_PREFIX + "ENDPOINT"
    settings = merge_parser_provider_settings(values).get("vlm_ocr", {})
    configured_endpoint = settings.get("endpoint") or next(
        (env[endpoint_var] for _, env in env_layers if env.get(endpoint_var)),
        "",
    )
    endpoint = configured_endpoint if isinstance(configured_endpoint, str) else ""

    def yaml_pair(source, config):
        providers = config.get("parser_providers")
        entry = providers.get("vlm_ocr") if isinstance(providers, Mapping) else None
        if not isinstance(entry, Mapping):
            return source, None, None
        return source, entry.get("credential_endpoint"), entry.get("api_key")

    layers = (
        yaml_pair("kb", _read_raw_kb_yaml(kb_dir)),
        yaml_pair("global", cfg.load_global_config()),
        *(
            (
                source,
                env.get(_VLM_ENV_PREFIX + "CREDENTIAL_ENDPOINT") or env.get(endpoint_var),
                env.get(_VLM_ENV_PREFIX + "API_KEY"),
            )
            for source, env in env_layers
        ),
    )
    credential = match_paired_credential(endpoint, layers, identify=vlm_completion_url)
    if credential.key is None and any(key and not binding for _, binding, key in layers):
        return PairedCredential(endpoint, source="needs_confirmation")
    return credential


def _build_parser_config(
    provider_id: str, raw: Mapping[str, Any], environment: Mapping[str, str], vlm_credential
) -> ParserConfig:
    from ultrakb.parsing.contracts import ParserConfig

    endpoint, api_key, model = raw.get("endpoint"), raw.get("api_key"), raw.get("model")
    if provider_id == "vlm_ocr":
        endpoint, api_key = vlm_credential["endpoint"], vlm_credential["key"]
        model = model or environment.get(_VLM_ENV_PREFIX + "MODEL")
    executable_path = raw.get("executable_path")
    enabled = raw.get("enabled")
    if not isinstance(enabled, bool):
        enabled = True
    timeout_raw = raw.get("timeout_seconds", 120.0)
    try:
        timeout = float(timeout_raw)
        if timeout <= 0:
            timeout = 120.0
    except (TypeError, ValueError):
        timeout = 120.0
    raw_options = raw.get("options")
    options: dict[str, Any] = dict(raw_options) if isinstance(raw_options, Mapping) else {}
    if provider_id == "vlm_ocr":
        from ultrakb.parsing.external_providers import VLM_NEEDS_KEY_CONFIRMATION

        options[VLM_NEEDS_KEY_CONFIRMATION] = vlm_credential["source"] == "needs_confirmation"
    return ParserConfig(
        provider_id=provider_id,
        enabled=enabled,
        endpoint=str(endpoint).strip() if isinstance(endpoint, str) and endpoint.strip() else None,
        api_key=str(api_key).strip() if isinstance(api_key, str) and api_key.strip() else None,
        model=str(model).strip() if isinstance(model, str) and model.strip() else None,
        executable_path=(
            str(executable_path).strip()
            if isinstance(executable_path, str) and executable_path.strip()
            else None
        ),
        timeout_seconds=timeout,
        options=options,
    )


def resolve_parser_configs(kb_dir: Path | None = None) -> tuple[str, dict[str, ParserConfig]]:
    """Resolve effective active ``parser_provider`` and per-provider :class:`ParserConfig`."""
    from dataclasses import asdict

    from ultrakb.config_snapshot import configuration_environment
    from ultrakb.config_state import active_values

    captured = active_values(kb_dir) if kb_dir is not None else None
    if captured is not None:
        values = captured["effective"]
        environment = captured["environment"]
        vlm = captured.get("vlm_ocr_credential") or {
            "endpoint": merge_parser_provider_settings(values).get("vlm_ocr", {}).get("endpoint"),
            "key": None,
            "source": "unconfigured",
        }
    else:
        cfg = _cfg()
        values = (
            cfg.resolve_effective_config(kb_dir)[0]
            if kb_dir is not None
            else cfg.load_global_config()
        )
        environment = configuration_environment(kb_dir)
        vlm = asdict(capture_vlm_credential(kb_dir, values))

    entries = merge_parser_provider_settings(values)
    office = entries.setdefault("local_libreoffice", {})
    office.setdefault("executable_path", values.get("office_runtime_path"))
    legacy_timeout = values.get("office_timeout_seconds")
    if isinstance(legacy_timeout, (int, float)) and not isinstance(legacy_timeout, bool):
        office.setdefault("timeout_seconds", legacy_timeout)

    resolved = {
        pid: _build_parser_config(pid, entries.get(pid, {}), environment, vlm)
        for pid in SUPPORTED_PARSER_PROVIDERS
    }
    return resolve_parser_provider(values), resolved


def update_parser_settings(
    parser_provider: str | None = None,
    providers: Mapping[str, Mapping[str, Any]] | None = None,
    *,
    kb_dir: Path | None = None,
) -> tuple[str, dict[str, ParserConfig]]:
    """Persist parser provider selection and provider-specific configuration."""
    cfg = _cfg()
    if parser_provider is not None:
        cleaned = parser_provider.strip().lower()
        if cleaned not in SUPPORTED_PARSER_PROVIDERS:
            valid = ", ".join(SUPPORTED_PARSER_PROVIDERS)
            raise ValueError(f"Unsupported parser_provider {parser_provider!r}; expected: {valid}")
        parser_provider = cleaned

    def _apply(target: dict[str, Any]) -> None:
        if parser_provider is not None:
            target["parser_provider"] = parser_provider
        if providers is not None:
            existing = target.get("parser_providers")
            merged: dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
            for pid, entry in providers.items():
                if pid not in SUPPORTED_PARSER_PROVIDERS:
                    raise ValueError(f"Unsupported parser provider {pid!r}")
                prev = merged.get(pid)
                entry_dict = dict(prev) if isinstance(prev, dict) else {}
                for k, v in entry.items():
                    if pid == "vlm_ocr" and k == "credential_endpoint":
                        continue
                    if v is None:
                        entry_dict.pop(k, None)
                    else:
                        entry_dict[k] = v
                merged[pid] = entry_dict
            target["parser_providers"] = merged
            vlm_update = providers.get("vlm_ocr", {})
            if "api_key" in vlm_update:
                from ultrakb.parsing.external_providers import vlm_completion_url

                entry_dict = merged["vlm_ocr"]
                entry_dict.pop("credential_endpoint", None)
                key = entry_dict.get("api_key")
                if isinstance(key, str) and key.strip():
                    inheritance = (cfg.load_global_config(), target) if kb_dir else (target,)
                    values = {"parser_providers": merge_parser_provider_settings(*inheritance)}
                    binding = vlm_completion_url(capture_vlm_credential(kb_dir, values).endpoint)
                    if binding is None:
                        raise ValueError("保存 VLM OCR 密钥前需要有效的端点")
                    entry_dict["credential_endpoint"] = binding
                else:
                    entry_dict.pop("api_key", None)

    if kb_dir is None:
        with cfg._with_global_config_lock():
            gc = cfg._load_global_config_unlocked()
            _apply(gc)
            cfg._atomic_yaml_dump(cfg.GLOBAL_CONFIG_PATH, gc)
    else:
        from ultrakb.locks import file_write_lock

        kb_path = kb_dir / ".ultrakb" / "config.yaml"
        lock_path = kb_dir / ".ultrakb" / ".config.lock"
        with file_write_lock(lock_path):
            raw = _read_raw_kb_yaml(kb_dir)
            _apply(raw)
            cfg.save_config(kb_path, raw)

    return resolve_parser_configs(kb_dir)


__all__ = [
    "DEFAULT_PARSER_PROVIDER",
    "DEFAULT_VALIDATION_MODE_NAME",
    "KB_NAME_RE",
    "SUPPORTED_PARSER_PROVIDERS",
    "_is_kb_dir",
    "_root_child_names",
    "default_kb_root_dir",
    "kb_root_dir",
    "register_kb",
    "register_kb_alias",
    "registered_kbs",
    "resolve_init_kb_dir",
    "resolve_kb_alias",
    "resolve_parser_configs",
    "resolve_parser_provider",
    "resolve_validation_mode",
    "resolve_validation_policy",
    "update_parser_settings",
    "update_validation_mode",
    "validate_kb_name",
]
