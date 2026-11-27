"""Sidecar model connections, pluggable parser providers, and validation settings routes."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, replace
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from ultrakb.api_helpers import _resolve_kb, require_bearer_token
from ultrakb.application.connection_templates import CONNECTION_TEMPLATES
from ultrakb.application.model_connections import (
    read_connection_state,
    verify_model_connection,
)
from ultrakb.application.model_providers import (
    ApiProtocol,
    activate_model_provider,
    delete_model_provider,
    discover_provider_models,
    list_model_providers,
    upsert_model_provider,
)
from ultrakb.config_registry import (
    resolve_parser_configs,
    resolve_validation_policy,
    update_parser_settings,
    update_validation_mode,
)
from ultrakb.context.workers import run_blocking

if TYPE_CHECKING:
    from ultrakb.parsing.contracts import ParserConfig

connections_router = APIRouter(dependencies=[Depends(require_bearer_token)])


class ConnectionTestRequest(BaseModel):
    kb: str | None = None
    timeout: float = Field(default=20.0, gt=0.0, le=60.0)
    model: str | None = None
    api_key: str | None = None
    api_base: str | None = None
    openai_api_base: str | None = None
    provider_id: str | None = None
    api_protocol: ApiProtocol | None = None


class ProviderModelEntryRequest(BaseModel):
    id: str = Field(..., min_length=1)
    name: str | None = None
    context_window: int | None = Field(default=None, gt=0)
    max_tokens: int | None = Field(default=None, gt=0)
    input_types: list[Literal["text", "image"]] = Field(default_factory=lambda: ["text"])


class ProviderUpsertRequest(BaseModel):
    display_name: str | None = None
    declared: bool | None = None
    api_protocol: Literal[
        "openai-completions",
        "openai-responses",
        "anthropic-messages",
        "google-generative-ai",
    ] = "openai-completions"
    base_url: str | None = None
    models: list[ProviderModelEntryRequest] | None = None
    api_key: str | None = None
    clear_api_key: bool = False
    active_model: str | None = None
    set_active: bool = True


class ProviderActivateRequest(BaseModel):
    provider_id: str = Field(..., min_length=1)
    model_id: str | None = None


class ModelDiscoverRequest(BaseModel):
    provider_id: str | None = None
    base_url: str | None = None
    api_protocol: Literal[
        "openai-completions",
        "openai-responses",
        "anthropic-messages",
        "google-generative-ai",
    ] = "openai-completions"
    api_key: str | None = None
    timeout: float = Field(default=10.0, gt=0.0, le=30.0)


class ParserProbeRequest(BaseModel):
    provider_id: str = Field(..., min_length=1)
    kb: str | None = None
    enabled: bool = True
    endpoint: str | None = None
    api_key: str | None = None
    model: str | None = None
    executable_path: str | None = None
    timeout_seconds: float = Field(default=10.0, gt=0.0, le=120.0)


class ParserSettingsUpdateRequest(BaseModel):
    kb: str | None = None
    parser_provider: str | None = None
    providers: dict[str, dict[str, Any]] | None = None


class ValidationSettingsUpdateRequest(BaseModel):
    kb: str | None = None
    mode: Literal["lenient", "strict"] | None = None
    allow_partial_publish: bool | None = None
    enable_llm_link_disambiguation: bool | None = None


async def _optional_kb_dir(kb: str | None) -> Path | None:
    if kb is None or not kb.strip():
        return None
    return await asyncio.to_thread(_resolve_kb, kb)


def _redact_parser_config(cfg: ParserConfig) -> dict[str, Any]:
    return {
        "provider_id": cfg.provider_id,
        "enabled": cfg.enabled,
        "endpoint": cfg.endpoint,
        "has_api_key": bool(cfg.api_key),
        "model": cfg.model,
        "executable_path": cfg.executable_path,
        "timeout_seconds": cfg.timeout_seconds,
    }


@connections_router.get("/api/v1/connections/status")
async def connection_status_endpoint(
    kb: str | None = Query(default=None),
) -> dict[str, Any]:
    kb_dir = await _optional_kb_dir(kb)
    try:
        state = await asyncio.to_thread(read_connection_state, kb_dir)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unable to read connection status: {exc}",
        ) from exc
    return {
        "kb": kb,
        **asdict(state),
        "capabilities": list(state.capabilities),
    }


@connections_router.get("/api/v1/connections/templates")
async def connection_templates_endpoint() -> dict[str, Any]:
    return {"templates": [asdict(item) for item in CONNECTION_TEMPLATES]}


@connections_router.post("/api/v1/connections/test")
async def connection_test_endpoint(
    request: ConnectionTestRequest | None = None,
) -> dict[str, Any]:
    req = request or ConnectionTestRequest()
    kb_dir = await _optional_kb_dir(req.kb)
    cancelled = Event()
    draft_api_base = req.api_base if req.api_base is not None else req.openai_api_base
    try:
        state = await run_blocking(
            lambda: verify_model_connection(
                kb_dir,
                cancelled=cancelled.is_set,
                timeout=req.timeout,
                model=req.model,
                api_key=req.api_key,
                api_base=draft_api_base,
                provider_id=req.provider_id,
                api_protocol=req.api_protocol,
            ),
            on_cancel=cancelled.set,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Connection test failed: {exc}",
        ) from exc
    return {
        "kb": req.kb,
        **asdict(state),
        "capabilities": list(state.capabilities),
    }


@connections_router.get("/api/v1/connections/providers")
async def list_providers_endpoint(
    kb: str | None = Query(default=None),
) -> dict[str, Any]:
    kb_dir = await _optional_kb_dir(kb)
    return await asyncio.to_thread(list_model_providers, kb_dir)


@connections_router.put("/api/v1/connections/providers/{provider_id}")
async def upsert_provider_endpoint(
    provider_id: str,
    request: ProviderUpsertRequest,
) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(
            upsert_model_provider,
            provider_id,
            display_name=request.display_name,
            declared=request.declared,
            api_protocol=request.api_protocol,
            base_url=request.base_url,
            models=[m.model_dump(exclude_none=True) for m in request.models]
            if request.models is not None
            else None,
            api_key=request.api_key,
            clear_api_key=request.clear_api_key,
            active_model=request.active_model,
            set_active=request.set_active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@connections_router.delete("/api/v1/connections/providers/{provider_id}")
async def delete_provider_endpoint(provider_id: str) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(delete_model_provider, provider_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@connections_router.post("/api/v1/connections/providers/activate")
async def activate_provider_endpoint(request: ProviderActivateRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(
            activate_model_provider,
            request.provider_id,
            request.model_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@connections_router.post("/api/v1/connections/models/discover")
async def discover_models_endpoint(request: ModelDiscoverRequest) -> dict[str, Any]:
    try:
        models = await asyncio.to_thread(
            discover_provider_models,
            base_url=request.base_url,
            api_protocol=request.api_protocol,
            api_key=request.api_key,
            provider_id=request.provider_id,
            timeout=request.timeout,
        )
        return {"models": models}
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@connections_router.get("/api/v1/parsers/providers")
async def parser_providers_get_endpoint(
    kb: str | None = Query(default=None),
) -> dict[str, Any]:
    kb_dir = await _optional_kb_dir(kb)

    def _collect() -> dict[str, Any]:
        from ultrakb.parsing.registry import create_default_parser_registry

        active, configs = resolve_parser_configs(kb_dir)
        registry = create_default_parser_registry(configs=configs, preferred_provider=active)
        statuses = registry.probe_all(active_network_probe=False)
        return {
            "kb": kb,
            "active_provider": active,
            "providers": [
                {
                    **item.to_dict(),
                    "config": _redact_parser_config(configs[item.provider_id]),
                }
                for item in statuses
            ],
        }

    return await asyncio.to_thread(_collect)


@connections_router.put("/api/v1/parsers/providers")
async def parser_providers_put_endpoint(
    request: ParserSettingsUpdateRequest,
) -> dict[str, Any]:
    kb_dir = await _optional_kb_dir(request.kb)

    def _save() -> dict[str, Any]:
        from ultrakb.parsing.registry import create_default_parser_registry

        active, configs = update_parser_settings(
            request.parser_provider,
            request.providers,
            kb_dir=kb_dir,
        )
        registry = create_default_parser_registry(configs=configs, preferred_provider=active)
        statuses = registry.probe_all(active_network_probe=False)
        return {
            "kb": request.kb,
            "active_provider": active,
            "providers": [
                {
                    **item.to_dict(),
                    "config": _redact_parser_config(configs[item.provider_id]),
                }
                for item in statuses
            ],
        }

    try:
        return await asyncio.to_thread(_save)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@connections_router.post("/api/v1/parsers/probe")
async def parser_probe_endpoint(
    request: ParserProbeRequest,
) -> dict[str, Any]:
    kb_dir = await _optional_kb_dir(request.kb)

    def _probe() -> dict[str, Any]:
        from ultrakb.parsing.contracts import ParserConfig
        from ultrakb.parsing.external_providers import (
            VLM_NEEDS_KEY_CONFIRMATION,
            vlm_completion_url,
        )
        from ultrakb.parsing.registry import create_default_parser_registry

        active, configs = resolve_parser_configs(kb_dir)
        registry = create_default_parser_registry(configs=configs, preferred_provider=active)
        base_cfg = configs.get(request.provider_id) or ParserConfig(provider_id=request.provider_id)
        endpoint = request.endpoint if request.endpoint is not None else base_cfg.endpoint
        inherit_key = request.provider_id != "vlm_ocr" or (
            vlm_completion_url(endpoint) == vlm_completion_url(base_cfg.endpoint)
        )
        options = base_cfg.options
        if request.provider_id == "vlm_ocr" and (not inherit_key or request.api_key is not None):
            options = {**options, VLM_NEEDS_KEY_CONFIRMATION: False}
        override = replace(
            base_cfg,
            enabled=request.enabled,
            endpoint=endpoint,
            api_key=request.api_key
            if request.api_key is not None
            else (base_cfg.api_key if inherit_key else None),
            model=request.model if request.model is not None else base_cfg.model,
            executable_path=(
                request.executable_path
                if request.executable_path is not None
                else base_cfg.executable_path
            ),
            timeout_seconds=request.timeout_seconds,
            options=options,
        )
        result = registry.probe(request.provider_id, config=override, active_network_probe=True)
        return result.to_dict()

    try:
        return await asyncio.to_thread(_probe)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@connections_router.get("/api/v1/settings/validation")
async def validation_settings_get_endpoint(
    kb: str | None = Query(default=None),
) -> dict[str, Any]:
    kb_dir = await _optional_kb_dir(kb)
    policy, source = await asyncio.to_thread(resolve_validation_policy, kb_dir)
    return {
        "kb": kb,
        "mode": policy.mode.value,
        "source": source,
        "policy": policy.to_dict(),
    }


@connections_router.put("/api/v1/settings/validation")
async def validation_settings_put_endpoint(
    request: ValidationSettingsUpdateRequest,
) -> dict[str, Any]:
    kb_dir = await _optional_kb_dir(request.kb)
    try:
        policy, source = await asyncio.to_thread(
            update_validation_mode,
            request.mode,
            kb_dir=kb_dir,
            allow_partial_publish=request.allow_partial_publish,
            enable_llm_link_disambiguation=request.enable_llm_link_disambiguation,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {
        "kb": request.kb,
        "mode": policy.mode.value,
        "source": source,
        "policy": policy.to_dict(),
    }


__all__ = ["connections_router"]
