"""Read the configured endpoint and its matching credential as one binding."""

from ultrakb import config


def saved_provider_connection(provider_id: str) -> tuple[str, str, str]:
    from .model_providers import BUILTIN_BY_ID, _read_global_env_map, derive_provider_env_key

    pid = provider_id.strip().lower()
    with config._with_global_config_lock(recover=False):
        saved = config._load_global_config_unlocked().get("model_providers")
        profile = saved.get(pid) if isinstance(saved, dict) else None
        if isinstance(profile, dict):
            return (
                str(profile.get("base_url") or "").strip().rstrip("/"),
                str(profile.get("api_protocol") or "openai-completions"),
                _read_global_env_map().get(derive_provider_env_key(pid), "").strip(),
            )
    builtin = BUILTIN_BY_ID.get(pid)
    if builtin:
        return builtin.default_base_url.rstrip("/"), builtin.api_protocol, ""
    return "", "", ""
