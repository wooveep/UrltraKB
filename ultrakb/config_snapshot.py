"""Read an immutable execution recipe without migration or journal recovery."""

import json
import os
from dataclasses import asdict
from importlib import import_module
from pathlib import Path

from dotenv import dotenv_values

from ultrakb import config
from ultrakb.config_state import ConfigSnapshot, live_configuration


def initialize_sdk_environment() -> None:
    """Resolve the SDK's lazy dotenv dependency before preparing or capturing settings."""
    import_module("pageindex")


def configuration_environment(kb_dir: Path | None) -> dict[str, str]:
    """Apply the same dotenv precedence to settings reads and execution capture."""
    environment = dict(os.environ)
    for key, value in dotenv_values(config.GLOBAL_CONFIG_DIR / ".env").items():
        if value and not environment.get(key):
            environment[key] = value
    if kb_dir is not None:
        for key, value in dotenv_values(kb_dir / ".env").items():
            if value:
                environment[key] = value
    return environment


def bind_model_environment(
    environment: dict[str, str],
    model: str,
    bundle: config.LlmCredentialBundle,
    *,
    replace_missing: bool,
) -> None:
    provider = model.split("/", 1)[0].upper() if "/" in model else "OPENAI"
    for key in {f"{provider}_API_KEY", "OPENAI_API_KEY", "LLM_API_KEY"}:
        if bundle.api_key:
            environment[key] = bundle.api_key
        elif replace_missing:
            environment.pop(key, None)
    if bundle.base_url:
        environment["OPENAI_API_BASE"] = bundle.base_url
    elif replace_missing:
        environment.pop("OPENAI_API_BASE", None)


def read_snapshot(
    kb_dir: Path,
    *,
    bundle: config.LlmCredentialBundle | None = None,
    model_override: str | None = None,
    **wait_options,
) -> ConfigSnapshot:
    # PageIndex initializes dotenv on import. Freeze the actual SDK environment,
    # including lazy/fresh worker entry, before resolving any credentials.
    initialize_sdk_environment()
    paths = (
        kb_dir / ".ultrakb/config.yaml",
        kb_dir / ".env",
        config.GLOBAL_CONFIG_PATH,
        config.GLOBAL_CONFIG_DIR / ".env",
    )

    def read_versions() -> list[bytes | None]:
        return [path.read_bytes() if path.exists() else None for path in paths]

    with live_configuration(), config._with_global_config_lock(recover=False, **wait_options):
        for _ in range(3):
            before = read_versions()
            effective, sources = config.resolve_effective_config(kb_dir)
            if model_override is not None:
                effective = {**effective, "model": model_override}
                sources = {**sources, "model": "explicit"}
            config.validate_runtime_config(effective)
            raw = config.load_config(paths[0])
            config.validate_runtime_config(raw, allow_inherited=True)
            environment = configuration_environment(kb_dir)
            selected_bundle = (
                bundle
                if bundle is not None
                else config.resolve_credential_bundle(kb_dir, model=effective["model"])
            )
            _, credential_sources = config.resolve_connection_credentials(
                kb_dir, model=effective["model"]
            )
            if bundle is not None:
                credential_sources = {key: "explicit" for key in asdict(bundle)}
            from ultrakb.model_tokenizer import tokenizer_asset
            from ultrakb.recognition_config import capture_connections

            asset = tokenizer_asset(effective)
            recognition = capture_connections(kb_dir, effective, selected_bundle)
            from ultrakb.config_registry import capture_vlm_credential

            vlm_credential = capture_vlm_credential(kb_dir, effective)
            if read_versions() != before:
                continue
            bind_model_environment(
                environment,
                effective["model"],
                selected_bundle,
                replace_missing=bundle is not None or credential_sources["api_key"] == "global",
            )
            from litellm.litellm_core_utils.get_model_cost_map import get_model_cost_map_source_info

            model_table = get_model_cost_map_source_info()
            if model_table["source"] == "local":
                environment["LITELLM_LOCAL_MODEL_COST_MAP"] = (
                    "true" if model_table["is_env_forced"] else "false"
                )
            return ConfigSnapshot(
                kb_dir=str(kb_dir),
                _payload=json.dumps(
                    {
                        "effective": effective,
                        "sources": sources,
                        "raw": raw,
                        "credentials": asdict(selected_bundle),
                        "credential_sources": credential_sources,
                        "global_config_dir": str(config.GLOBAL_CONFIG_DIR),
                        "environment": environment,
                        "model_table": model_table,
                        "tokenizer_asset": asset,
                        "recognition_connections": recognition,
                        "vlm_ocr_credential": asdict(vlm_credential),
                    },
                    ensure_ascii=False,
                ),
            )
    raise ValueError("Settings changed during capture; try starting the task again")
