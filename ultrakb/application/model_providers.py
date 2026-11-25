"""Multi-provider model registry, credential redaction, and live `/models` discovery.

Design mirrors the clean provider-first flow of DeepSeek Harness:
- Curated built-in catalog (DeepSeek, OpenAI, Anthropic, Gemini, Qwen, Kimi, Zhipu, Ollama)
- Hand-declared custom model API routes with explicit wire protocol & model list
- Write-only per-provider API keys stored in 0o600 `.env` (never returned plaintext)
- Zero-write read semantics when global config does not yet exist
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from ultrakb import config as _config_module
from ultrakb.application.settings import _has_line_separator, _merge_patch_env

ApiProtocol = Literal[
    "openai-completions",
    "openai-responses",
    "anthropic-messages",
    "google-generative-ai",
]

SUPPORTED_PROTOCOLS: tuple[ApiProtocol, ...] = (
    "openai-completions",
    "openai-responses",
    "anthropic-messages",
    "google-generative-ai",
)

PROVIDER_ID_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")


@dataclass(frozen=True)
class ModelEntrySpec:
    id: str
    name: str | None = None
    context_window: int | None = None
    max_tokens: int | None = None
    input_types: tuple[str, ...] = ("text",)


@dataclass(frozen=True)
class BuiltinProviderSpec:
    id: str
    display_name: str
    api_protocol: ApiProtocol
    default_base_url: str
    litellm_prefix: str
    key_required: bool
    env_hints: tuple[str, ...]
    default_models: tuple[ModelEntrySpec, ...]


BUILTIN_PROVIDERS: tuple[BuiltinProviderSpec, ...] = (
    BuiltinProviderSpec(
        id="deepseek",
        display_name="DeepSeek",
        api_protocol="openai-completions",
        default_base_url="https://api.deepseek.com/v1",
        litellm_prefix="deepseek",
        key_required=True,
        env_hints=("DEEPSEEK_API_KEY",),
        default_models=(
            ModelEntrySpec("deepseek-chat", "DeepSeek Chat", 128_000, 8_192, ("text",)),
            ModelEntrySpec("deepseek-reasoner", "DeepSeek Reasoner", 128_000, 64_000, ("text",)),
        ),
    ),
    BuiltinProviderSpec(
        id="openai",
        display_name="OpenAI",
        api_protocol="openai-completions",
        default_base_url="https://api.openai.com/v1",
        litellm_prefix="openai",
        key_required=True,
        env_hints=("OPENAI_API_KEY",),
        default_models=(
            ModelEntrySpec("gpt-4.1-mini", "GPT-4.1 mini", 1_000_000, 32_768, ("text", "image")),
            ModelEntrySpec("gpt-4.1", "GPT-4.1", 1_000_000, 32_768, ("text", "image")),
            ModelEntrySpec("o4-mini", "o4-mini", 200_000, 100_000, ("text", "image")),
        ),
    ),
    BuiltinProviderSpec(
        id="anthropic",
        display_name="Anthropic",
        api_protocol="anthropic-messages",
        default_base_url="https://api.anthropic.com",
        litellm_prefix="anthropic",
        key_required=True,
        env_hints=("ANTHROPIC_API_KEY",),
        default_models=(
            ModelEntrySpec(
                "claude-sonnet-4-20250514",
                "Claude Sonnet 4",
                200_000,
                64_000,
                ("text", "image"),
            ),
            ModelEntrySpec(
                "claude-3-7-sonnet-latest",
                "Claude 3.7 Sonnet",
                200_000,
                64_000,
                ("text", "image"),
            ),
        ),
    ),
    BuiltinProviderSpec(
        id="gemini",
        display_name="Google Gemini",
        api_protocol="google-generative-ai",
        default_base_url="https://generativelanguage.googleapis.com/v1beta",
        litellm_prefix="gemini",
        key_required=True,
        env_hints=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        default_models=(
            ModelEntrySpec(
                "gemini-2.5-flash", "Gemini 2.5 Flash", 1_000_000, 65_536, ("text", "image")
            ),
            ModelEntrySpec(
                "gemini-2.5-pro", "Gemini 2.5 Pro", 1_000_000, 65_536, ("text", "image")
            ),
        ),
    ),
    BuiltinProviderSpec(
        id="qwen",
        display_name="通义千问",
        api_protocol="openai-completions",
        default_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        litellm_prefix="openai",
        key_required=True,
        env_hints=("DASHSCOPE_API_KEY",),
        default_models=(
            ModelEntrySpec("qwen-plus", "Qwen Plus", 131_072, 16_384, ("text",)),
            ModelEntrySpec("qwen-max", "Qwen Max", 131_072, 16_384, ("text",)),
            ModelEntrySpec("qwen-turbo", "Qwen Turbo", 1_000_000, 16_384, ("text",)),
        ),
    ),
    BuiltinProviderSpec(
        id="kimi",
        display_name="Kimi (Moonshot)",
        api_protocol="openai-completions",
        default_base_url="https://api.moonshot.cn/v1",
        litellm_prefix="openai",
        key_required=True,
        env_hints=("MOONSHOT_API_KEY",),
        default_models=(
            ModelEntrySpec("kimi-k2-0711-preview", "Kimi K2", 128_000, 16_384, ("text",)),
            ModelEntrySpec("moonshot-v1-128k", "Moonshot v1 128K", 128_000, 8_192, ("text",)),
        ),
    ),
    BuiltinProviderSpec(
        id="zhipu",
        display_name="智谱 GLM",
        api_protocol="openai-completions",
        default_base_url="https://open.bigmodel.cn/api/paas/v4",
        litellm_prefix="openai",
        key_required=True,
        env_hints=("ZHIPUAI_API_KEY",),
        default_models=(
            ModelEntrySpec("glm-4.5", "GLM-4.5", 128_000, 16_384, ("text",)),
            ModelEntrySpec("glm-4-flash", "GLM-4 Flash", 128_000, 8_192, ("text",)),
        ),
    ),
    BuiltinProviderSpec(
        id="ollama",
        display_name="Ollama 本地",
        api_protocol="openai-completions",
        default_base_url="http://127.0.0.1:11434/v1",
        litellm_prefix="ollama",
        key_required=False,
        env_hints=(),
        default_models=(
            ModelEntrySpec("qwen2.5:14b", "Qwen 2.5 14B", 32_768, 8_192, ("text",)),
            ModelEntrySpec("deepseek-r1:14b", "DeepSeek R1 14B", 65_536, 8_192, ("text",)),
        ),
    ),
)

BUILTIN_BY_ID: dict[str, BuiltinProviderSpec] = {spec.id: spec for spec in BUILTIN_PROVIDERS}


def derive_provider_env_key(provider_id: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", provider_id.strip()).strip("_").upper()
    return f"ULTRAKB_PROVIDER_{slug}_API_KEY"


def mask_secret(value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    raw = value.strip()
    if len(raw) <= 8:
        return "••••••••"
    return f"{raw[:4]}••••{raw[-4:]}"


def build_litellm_model_id(
    provider_id: str,
    model_id: str,
    api_protocol: str,
    base_url: str | None,
) -> str:
    """Resolve the LiteLLM-compatible model string without double-prefixing."""
    cleaned = model_id.strip()
    if "/" in cleaned:
        return cleaned
    builtin = BUILTIN_BY_ID.get(provider_id)
    if builtin is not None:
        # Custom base_url on deepseek or other OpenAI-compatible gateway uses openai/ routing.
        if (
            builtin.id == "deepseek"
            and base_url
            and "deepseek.com" not in base_url.lower()
            and api_protocol in {"openai-completions", "openai-responses"}
        ):
            return f"openai/{cleaned}"
        return f"{builtin.litellm_prefix}/{cleaned}"
    if api_protocol == "anthropic-messages":
        return f"anthropic/{cleaned}"
    if api_protocol == "google-generative-ai":
        return f"gemini/{cleaned}"
    return f"openai/{cleaned}"


def _sync_active_model_capacity(
    gc: dict[str, Any],
    *,
    litellm_model: str,
    chosen_model_id: str,
    models_list: list[dict[str, Any]],
    base_url: str,
) -> None:
    """Keep global `model_capacity` aligned with the newly activated provider model."""
    from ultrakb.execution_capacity import _applies_to_matches
    from ultrakb.model_capabilities import connection_capacity

    matched = next(
        (
            m
            for m in models_list
            if isinstance(m, dict) and str(m.get("id") or "") == chosen_model_id
        ),
        None,
    )
    raw_ctx = matched.get("context_window") if isinstance(matched, dict) else None
    raw_out = matched.get("max_tokens") if isinstance(matched, dict) else None
    ctx_win = (
        int(raw_ctx)
        if isinstance(raw_ctx, int) and not isinstance(raw_ctx, bool) and raw_ctx > 0
        else None
    )
    max_out = (
        int(raw_out)
        if isinstance(raw_out, int) and not isinstance(raw_out, bool) and raw_out > 0
        else None
    )

    if ctx_win is not None:
        raw_reserve = max_out if max_out is not None else max(4096, ctx_win // 8)
        output_reserve = min(65536, max(4096, raw_reserve), max(1024, ctx_win // 2))
        cap: dict[str, Any] = {
            "applies_to_model": litellm_model,
            "context_window_tokens": ctx_win,
            "output_reserve_tokens": output_reserve,
            "measurement": "utf8_token_upper_bound",
            "provenance": f"model-provider:{base_url}" if base_url else "model-provider",
            "schema_version": 1,
        }
        if max_out is not None:
            cap["max_output_tokens"] = max_out
        gc["model_capacity"] = cap
        return

    preset = connection_capacity(litellm_model, base_url or None)
    if preset is not None:
        gc["model_capacity"] = {**preset, "schema_version": 1}
        return

    existing = gc.get("model_capacity")
    if isinstance(existing, dict):
        applies_to = existing.get("applies_to_model")
        if isinstance(applies_to, str) and not _applies_to_matches(applies_to, litellm_model):
            gc.pop("model_capacity", None)


def _read_global_env_map() -> dict[str, str]:
    env_path = _config_module.GLOBAL_CONFIG_DIR / ".env"
    if not env_path.exists():
        return {}
    from dotenv import dotenv_values

    return {
        k: v
        for k, v in dotenv_values(str(env_path)).items()
        if isinstance(k, str) and isinstance(v, str) and v.strip()
    }


def _validate_http_url(url: str) -> str:
    cleaned = url.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("请输入有效的 HTTP 或 HTTPS API 地址。")
    return cleaned


def _normalize_models(raw_models: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not raw_models:
        return []
    seen: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_models):
        if not isinstance(entry, dict):
            raise ValueError(f"模型 #{idx + 1} 格式无效。")
        model_id = str(entry.get("id") or "").strip()
        if not model_id:
            raise ValueError(f"模型 #{idx + 1}：模型 ID 不能为空。")
        if model_id in seen:
            raise ValueError(f"模型 ID “{model_id}” 重复，每个模型 ID 只能出现一次。")
        seen.add(model_id)
        item: dict[str, Any] = {"id": model_id}
        name = entry.get("name")
        if isinstance(name, str) and name.strip():
            item["name"] = name.strip()
        for num_field in ("context_window", "max_tokens"):
            val = entry.get(num_field)
            if val is not None and val != "":
                try:
                    num = int(val)
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"模型 “{model_id}” 的 {num_field} 必须是正整数。") from exc
                if num <= 0:
                    raise ValueError(f"模型 “{model_id}” 的 {num_field} 必须大于 0。")
                item[num_field] = num
        raw_inputs = entry.get("input_types")
        if isinstance(raw_inputs, (list, tuple)):
            inputs = [str(v) for v in raw_inputs if v in {"text", "image"}]
            item["input_types"] = inputs or ["text"]
        else:
            item["input_types"] = ["text"]
        normalized.append(item)
    return normalized


def _serialize_builtin_catalog() -> list[dict[str, Any]]:
    return [
        {
            "id": spec.id,
            "display_name": spec.display_name,
            "api_protocol": spec.api_protocol,
            "default_base_url": spec.default_base_url,
            "key_required": spec.key_required,
            "env_hints": list(spec.env_hints),
            "default_models": [
                {
                    "id": m.id,
                    "name": m.name,
                    "context_window": m.context_window,
                    "max_tokens": m.max_tokens,
                    "input_types": list(m.input_types),
                }
                for m in spec.default_models
            ],
        }
        for spec in BUILTIN_PROVIDERS
    ]


def _infer_legacy_provider(gc: dict[str, Any], env_map: dict[str, str]) -> dict[str, Any] | None:
    """Synthesize a visible provider entry from legacy flat `model`/`LLM_API_KEY` config."""
    raw_model = str(gc.get("model") or "").strip()
    raw_base = (env_map.get("OPENAI_API_BASE") or "").strip()
    raw_key = (env_map.get("LLM_API_KEY") or "").strip()
    if not raw_model and not raw_key and not raw_base:
        return None
    lower_model = raw_model.lower()
    lower_base = raw_base.lower()
    if "deepseek" in lower_base or lower_model.startswith("deepseek/"):
        pid = "deepseek" if (not lower_base or "deepseek.com" in lower_base) else "custom-gateway"
    elif lower_model.startswith("anthropic/") or "anthropic.com" in lower_base:
        pid = "anthropic"
    elif lower_model.startswith("gemini/") or "generativelanguage" in lower_base:
        pid = "gemini"
    elif lower_model.startswith("ollama/") or "11434" in lower_base:
        pid = "ollama"
    elif "dashscope" in lower_base:
        pid = "qwen"
    elif "moonshot" in lower_base:
        pid = "kimi"
    elif "bigmodel" in lower_base:
        pid = "zhipu"
    elif raw_base and "openai.com" not in lower_base:
        pid = "custom-gateway"
    else:
        pid = "openai"

    builtin = BUILTIN_BY_ID.get(pid)
    bare_model = raw_model.split("/", 1)[1] if "/" in raw_model else raw_model
    models = [{"id": bare_model, "input_types": ["text"]}] if bare_model else []
    return {
        "id": pid,
        "display_name": builtin.display_name if builtin else "自定义模型网关",
        "declared": builtin is None,
        "api_protocol": builtin.api_protocol if builtin else "openai-completions",
        "base_url": raw_base or (builtin.default_base_url if builtin else ""),
        "default_base_url": builtin.default_base_url if builtin else None,
        "key_required": builtin.key_required if builtin else True,
        "has_api_key": bool(raw_key),
        "masked_api_key": mask_secret(raw_key),
        "models": models,
        "active_model": bare_model or (models[0]["id"] if models else ""),
        "is_active": True,
        "removable": True,
        "legacy_inferred": True,
    }


def list_model_providers(kb_dir: Path | None = None) -> dict[str, Any]:
    """Return configured providers (redacted), active selection, and built-in catalog.

    Strictly read-only: never creates config directories or lock files on cold start.
    """
    gc = _config_module.load_global_config()
    env_map = _read_global_env_map()
    stored = gc.get("model_providers")
    active_provider = str(gc.get("active_provider") or "").strip() or None
    active_model = str(gc.get("active_model") or "").strip() or None
    effective_model = str(gc.get("model") or "").strip() or None

    if kb_dir is not None:
        kb_eff, _ = _config_module.resolve_effective_config(kb_dir)
        effective_model = str(kb_eff.get("model") or effective_model or "").strip() or None

    providers: list[dict[str, Any]] = []
    if isinstance(stored, dict) and stored:
        for pid, raw in stored.items():
            if not isinstance(pid, str) or not isinstance(raw, dict):
                continue
            builtin = BUILTIN_BY_ID.get(pid)
            env_key = derive_provider_env_key(pid)
            provider_secret = env_map.get(env_key)
            if not provider_secret and active_provider == pid:
                provider_secret = env_map.get("LLM_API_KEY")
            raw_models_val = raw.get("models")
            raw_models: list[Any] = raw_models_val if isinstance(raw_models_val, list) else []
            models_list = [m for m in raw_models if isinstance(m, dict) and m.get("id")]
            if not models_list and builtin is not None:
                models_list = [
                    {
                        "id": m.id,
                        "name": m.name,
                        "context_window": m.context_window,
                        "max_tokens": m.max_tokens,
                        "input_types": list(m.input_types),
                    }
                    for m in builtin.default_models
                ]
            providers.append(
                {
                    "id": pid,
                    "display_name": str(
                        raw.get("display_name") or (builtin.display_name if builtin else pid)
                    ),
                    "declared": bool(raw.get("declared", builtin is None)),
                    "api_protocol": str(
                        raw.get("api_protocol")
                        or (builtin.api_protocol if builtin else "openai-completions")
                    ),
                    "base_url": str(
                        raw.get("base_url") or (builtin.default_base_url if builtin else "")
                    ),
                    "default_base_url": builtin.default_base_url if builtin else None,
                    "key_required": builtin.key_required if builtin else True,
                    "has_api_key": bool(provider_secret),
                    "masked_api_key": mask_secret(provider_secret),
                    "models": models_list,
                    "active_model": str(
                        raw.get("active_model") or (models_list[0]["id"] if models_list else "")
                    ),
                    "is_active": active_provider == pid,
                    "removable": True,
                }
            )
    else:
        legacy = _infer_legacy_provider(gc, env_map)
        if legacy is not None:
            providers.append(legacy)
            active_provider = legacy["id"]
            active_model = legacy["active_model"] or None

    return {
        "active_provider": active_provider,
        "active_model": active_model,
        "effective_model": effective_model,
        "providers": providers,
        "catalog": _serialize_builtin_catalog(),
        "protocols": list(SUPPORTED_PROTOCOLS),
    }


def upsert_model_provider(
    provider_id: str,
    *,
    display_name: str | None = None,
    declared: bool | None = None,
    api_protocol: str = "openai-completions",
    base_url: str | None = None,
    models: list[dict[str, Any]] | None = None,
    api_key: str | None = None,
    clear_api_key: bool = False,
    active_model: str | None = None,
    set_active: bool = True,
) -> dict[str, Any]:
    """Create or update a provider profile and synchronize active global credentials."""
    pid = provider_id.strip().lower()
    if not PROVIDER_ID_RE.fullmatch(pid):
        raise ValueError("Provider ID 需以小写字母开头，仅包含小写字母、数字和短横线。")
    if api_protocol not in SUPPORTED_PROTOCOLS:
        raise ValueError(f"不支持的 API 协议：{api_protocol}")
    if api_key is not None and _has_line_separator(api_key):
        raise ValueError("API 密钥不能包含换行符。")

    builtin = BUILTIN_BY_ID.get(pid)
    is_declared = (builtin is None) if declared is None else bool(declared)
    resolved_base = (
        _validate_http_url(base_url)
        if base_url and base_url.strip()
        else (builtin.default_base_url if builtin else "")
    )
    if is_declared and not resolved_base:
        raise ValueError("自定义模型 API 需要填写有效的 API 地址。")

    normalized_models = _normalize_models(models)
    if is_declared and not normalized_models:
        raise ValueError("自定义模型 API 至少需要添加一个模型。")
    if not normalized_models and builtin is not None:
        normalized_models = [asdict(m) for m in builtin.default_models]
        for entry in normalized_models:
            entry["input_types"] = list(entry["input_types"])

    chosen_model = (active_model or "").strip()
    if not chosen_model and normalized_models:
        chosen_model = normalized_models[0]["id"]

    env_key = derive_provider_env_key(pid)
    env_path = _config_module.GLOBAL_CONFIG_DIR / ".env"

    with _config_module._with_global_config_lock():
        gc = _config_module._load_global_config_unlocked()
        providers_map = gc.get("model_providers")
        if not isinstance(providers_map, dict):
            providers_map = {}

        env_updates: dict[str, str | None] = {}
        existing_env = _read_global_env_map()
        effective_secret = existing_env.get(env_key)
        if clear_api_key:
            env_updates[env_key] = None
            effective_secret = None
        elif api_key is not None and api_key.strip():
            env_updates[env_key] = api_key.strip()
            effective_secret = api_key.strip()

        profile: dict[str, Any] = {
            "display_name": (display_name or "").strip()
            or (builtin.display_name if builtin else pid),
            "declared": is_declared,
            "api_protocol": api_protocol,
            "base_url": resolved_base,
            "models": normalized_models,
            "active_model": chosen_model,
        }
        providers_map[pid] = profile
        gc["model_providers"] = providers_map

        should_activate = (
            set_active or not gc.get("active_provider") or gc.get("active_provider") == pid
        )
        if should_activate:
            gc["active_provider"] = pid
            if chosen_model:
                gc["active_model"] = chosen_model
                litellm_model = build_litellm_model_id(
                    pid, chosen_model, api_protocol, resolved_base
                )
                gc["model"] = litellm_model
                _sync_active_model_capacity(
                    gc,
                    litellm_model=litellm_model,
                    chosen_model_id=chosen_model,
                    models_list=normalized_models,
                    base_url=resolved_base,
                )
            env_updates["OPENAI_API_BASE"] = resolved_base or None
            if effective_secret:
                env_updates["LLM_API_KEY"] = effective_secret
            elif clear_api_key:
                env_updates["LLM_API_KEY"] = None

        if env_updates:
            _merge_patch_env(env_path, env_updates)
        _config_module._atomic_yaml_dump(_config_module.GLOBAL_CONFIG_PATH, gc)

    return list_model_providers()


def delete_model_provider(provider_id: str) -> dict[str, Any]:
    """Remove a saved provider profile and its managed API key."""
    pid = provider_id.strip().lower()
    env_key = derive_provider_env_key(pid)
    env_path = _config_module.GLOBAL_CONFIG_DIR / ".env"

    with _config_module._with_global_config_lock():
        gc = _config_module._load_global_config_unlocked()
        providers_map = gc.get("model_providers")
        if isinstance(providers_map, dict):
            providers_map.pop(pid, None)
            gc["model_providers"] = providers_map
        env_updates: dict[str, str | None] = {env_key: None}
        if gc.get("active_provider") == pid:
            gc.pop("active_provider", None)
            gc.pop("active_model", None)
            env_updates["LLM_API_KEY"] = None
            env_updates["OPENAI_API_BASE"] = None
        if env_path.exists():
            _merge_patch_env(env_path, env_updates)
        _config_module._atomic_yaml_dump(_config_module.GLOBAL_CONFIG_PATH, gc)

    return list_model_providers()


def activate_model_provider(
    provider_id: str,
    model_id: str | None = None,
) -> dict[str, Any]:
    """Switch the globally active provider and model in one atomic write."""
    pid = provider_id.strip().lower()
    env_key = derive_provider_env_key(pid)
    env_path = _config_module.GLOBAL_CONFIG_DIR / ".env"

    with _config_module._with_global_config_lock():
        gc = _config_module._load_global_config_unlocked()
        providers_map = gc.get("model_providers")
        if not isinstance(providers_map, dict) or pid not in providers_map:
            raise ValueError(f"未找到模型提供商：{provider_id}")
        profile = dict(providers_map[pid])
        raw_models = profile.get("models")
        models_list: list[dict[str, Any]] = (
            [m for m in raw_models if isinstance(m, dict)] if isinstance(raw_models, list) else []
        )
        chosen = (
            (model_id or "").strip()
            or str(profile.get("active_model") or "").strip()
            or (str(models_list[0].get("id")) if models_list else "")
        )
        if not chosen:
            raise ValueError("该提供商暂无可用模型，请先添加模型。")

        profile["active_model"] = chosen
        providers_map[pid] = profile
        gc["model_providers"] = providers_map
        gc["active_provider"] = pid
        gc["active_model"] = chosen
        base_url = str(profile.get("base_url") or "").strip()
        api_protocol = str(profile.get("api_protocol") or "openai-completions")
        litellm_model = build_litellm_model_id(pid, chosen, api_protocol, base_url)
        gc["model"] = litellm_model
        _sync_active_model_capacity(
            gc,
            litellm_model=litellm_model,
            chosen_model_id=chosen,
            models_list=models_list,
            base_url=base_url,
        )

        env_map = _read_global_env_map()
        secret = env_map.get(env_key)
        env_updates: dict[str, str | None] = {"OPENAI_API_BASE": base_url or None}
        if secret:
            env_updates["LLM_API_KEY"] = secret
        _merge_patch_env(env_path, env_updates)
        _config_module._atomic_yaml_dump(_config_module.GLOBAL_CONFIG_PATH, gc)

    return list_model_providers()


def discover_provider_models(
    *,
    base_url: str | None = None,
    api_protocol: str = "openai-completions",
    api_key: str | None = None,
    provider_id: str | None = None,
    timeout: float = 10.0,
) -> list[dict[str, Any]]:
    """Query a provider's live model-listing endpoint using unsaved draft or saved credentials."""
    import httpx

    env_map = _read_global_env_map()
    resolved_base = (base_url or "").strip().rstrip("/")
    resolved_key = (api_key or "").strip()
    if provider_id:
        pid = provider_id.strip().lower()
        if not resolved_key:
            resolved_key = (
                env_map.get(derive_provider_env_key(pid)) or env_map.get("LLM_API_KEY") or ""
            ).strip()
        if not resolved_base:
            builtin = BUILTIN_BY_ID.get(pid)
            if builtin is not None:
                resolved_base = builtin.default_base_url.rstrip("/")

    if not resolved_base:
        raise ValueError("请先填写 API 地址，再获取可用模型。")
    resolved_base = _validate_http_url(resolved_base)

    headers: dict[str, str] = {"Accept": "application/json"}
    params: dict[str, str] = {}
    if api_protocol == "anthropic-messages":
        url = (
            f"{resolved_base}/models"
            if resolved_base.endswith("/v1")
            else f"{resolved_base}/v1/models"
        )
        headers["anthropic-version"] = "2023-06-01"
        if resolved_key:
            headers["x-api-key"] = resolved_key
    elif api_protocol == "google-generative-ai":
        url = f"{resolved_base}/models"
        if resolved_key:
            params["key"] = resolved_key
    else:
        url = f"{resolved_base}/models"
        if resolved_key:
            headers["Authorization"] = f"Bearer {resolved_key}"

    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(url, headers=headers, params=params)
            if resp.status_code >= 400:
                raise ValueError(f"获取模型列表失败 (HTTP {resp.status_code})：{resp.text[:160]}")
            data = resp.json()
    except httpx.HTTPError as exc:
        raise ValueError(f"无法连接到 {url}：{exc}") from exc

    raw_items: list[Any] = []
    if isinstance(data, dict):
        if isinstance(data.get("data"), list):
            raw_items = data["data"]
        elif isinstance(data.get("models"), list):
            raw_items = data["models"]
    elif isinstance(data, list):
        raw_items = data

    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("id") or item.get("name") or "").strip()
        if raw_id.startswith("models/"):
            raw_id = raw_id[len("models/") :]
        if not raw_id or raw_id in seen:
            continue
        seen.add(raw_id)
        entry: dict[str, Any] = {"id": raw_id, "input_types": ["text"]}
        display = item.get("display_name") or item.get("displayName") or item.get("name")
        if isinstance(display, str) and display.strip() and display.strip() != raw_id:
            entry["name"] = display.strip()
        ctx = (
            item.get("context_length") or item.get("context_window") or item.get("inputTokenLimit")
        )
        if isinstance(ctx, int) and ctx > 0:
            entry["context_window"] = ctx
        max_out = (
            item.get("max_output_tokens") or item.get("max_tokens") or item.get("outputTokenLimit")
        )
        if isinstance(max_out, int) and max_out > 0:
            entry["max_tokens"] = max_out
        found.append(entry)

    return found
