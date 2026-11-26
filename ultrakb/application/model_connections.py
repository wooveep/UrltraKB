"""Connection readiness, bounded real probes and private cross-KB verification records.

Reading readiness never calls a model. Knowledge operations retain their existing
execution rules; the desktop gate uses this service without imposing an API/CLI wizard.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ultrakb import config
from ultrakb.application.connection_failures import connection_failure, failure_for_code
from ultrakb.compilation_report import report_compile_issue, report_diagnostic
from ultrakb.config import LlmCredentialBundle
from ultrakb.config_state import ConfigSnapshot
from ultrakb.locks import atomic_write_json, atomic_write_text, file_write_lock
from ultrakb.validation_policy import (
    DEFAULT_CONSERVATIVE_CONTEXT_WINDOW,
    DEFAULT_VALIDATION_MODE,
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationMode,
    ValidationSeverity,
    parse_validation_mode,
)

logger = logging.getLogger(__name__)

CAPABILITIES = ("文本响应", "一次工具调用及结果回读")
_RUNNING: set[str] = set()
_GUARD = threading.Lock()


@dataclass(frozen=True)
class Connection:
    model: str
    credentials: LlmCredentialBundle = field(repr=False)
    generation: dict = field(repr=False)
    sources: dict[str, str]
    identity: str = field(repr=False)
    missing: tuple[str, ...] = ()
    state_dir: Path = field(default_factory=lambda: config.GLOBAL_CONFIG_DIR, repr=False)
    legacy_identity: str | None = field(default=None, repr=False)
    capacity_reason: str | None = None


@dataclass(frozen=True)
class ConnectionState:
    state: str
    model: str
    message: str
    sources: dict[str, str] = field(default_factory=dict)
    tested_at: str | None = None
    capabilities: tuple[str, ...] = ()
    code: str | None = None
    capacity_ready: bool | None = None


class ConnectionCapabilityError(ValueError):
    pass


class _VerificationRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1]
    attempt: str = Field(pattern=r"^[a-f0-9]{32}$")
    state: Literal["testing", "passed", "failed", "unverified"]
    capabilities: list[str] = Field(default_factory=list)
    tested_at: datetime | None = None
    code: str | None = Field(default=None, max_length=40)
    message: str | None = Field(default=None, max_length=200)


def _connection_lock(root: Path):
    return (
        config._with_global_config_lock()
        if root == config.GLOBAL_CONFIG_DIR
        else file_write_lock(root / "global.lock")
    )


def _identity(material: dict, root: Path, *, create: bool = True) -> str:
    """A private, keyed identity; neither secret nor derived material enters feedback.

    When ``create=False`` and the key file does not yet exist, returns ``""``
    without creating any directory, lock file, or key material on disk.
    """
    key_path = root / "connection-identity.key"
    if not create:
        if not key_path.exists():
            return ""
        key = bytes.fromhex(key_path.read_text(encoding="utf-8").strip())
        if len(key) != 32:
            raise ValueError("Connection identity state needs recovery")
        return hmac.new(
            key, json.dumps(material, sort_keys=True).encode(), hashlib.sha256
        ).hexdigest()
    with _connection_lock(root):
        if not key_path.exists():
            key_path.parent.mkdir(parents=True, exist_ok=True)
            key_path.touch(mode=0o600)
            atomic_write_text(key_path, secrets.token_hex(32))
        key = bytes.fromhex(key_path.read_text(encoding="utf-8").strip())
        if len(key) != 32:
            raise ValueError("Connection identity state needs recovery")
        return hmac.new(
            key, json.dumps(material, sort_keys=True).encode(), hashlib.sha256
        ).hexdigest()


def connection_from_snapshot(
    snapshot: ConfigSnapshot, *, create_identity: bool = False
) -> Connection:
    """Use the immutable configuration actually captured after the execution lease."""
    return _from_values(snapshot.values(), create_identity=create_identity)


def _evaluate_connection_checks(
    model: str,
    bundle: LlmCredentialBundle,
    effective: dict,
    *,
    tokenizer_snapshot: dict | None = None,
) -> tuple[tuple[str, ...], str | None]:
    from ultrakb.llm_execution import _SDK_AUTH_PROVIDERS

    provider = model.split("/", 1)[0] if "/" in model else "openai"
    missing: list[str] = []
    if not model.strip():
        missing.append("填写模型名称")
    if not bundle.api_key and provider not in _SDK_AUTH_PROVIDERS:
        missing.append("填写此服务的 API Key（也可由启动环境或全局设置提供）")
    if bundle.base_url:
        parsed = urlsplit(bundle.base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            missing.append("填写有效的 http/https 服务地址")
    capacity_reason = None
    if not missing:
        from ultrakb.execution_capacity import capacity_policy
        from ultrakb.model_tokenizer import TokenMeasure

        try:
            TokenMeasure(
                capacity_policy(
                    effective,
                    custom_endpoint=bool(bundle.base_url),
                    tokenizer_snapshot=tokenizer_snapshot,
                    base_url=bundle.base_url,
                )
            )
        except (ValueError, OSError):
            mode = parse_validation_mode(
                effective.get("validation_mode"), default=DEFAULT_VALIDATION_MODE
            )
            if mode is ValidationMode.STRICT:
                capacity_reason = "模型容量未确认；AI 处理开始前需要配置当前服务的容量。"
            else:
                window = effective.get(
                    "conservative_context_window", DEFAULT_CONSERVATIVE_CONTEXT_WINDOW
                )
                capacity_reason = (
                    f"模型容量未显式配置；宽松模式将使用保守默认窗口（{window} tokens）估算。"
                )
    return tuple(missing), capacity_reason


def _from_values(values: dict, *, create_identity: bool = True) -> Connection:
    effective = values["effective"]
    model = effective["model"]
    credentials = dict(values["credentials"])
    origins = dict(values.get("credential_sources", {}))
    environment = values.get("environment", {})
    provider = model.split("/", 1)[0] if "/" in model else "openai"
    if credentials["api_key"] is None:
        credentials["api_key"] = environment.get(provider.upper() + "_API_KEY") or environment.get(
            "OPENAI_API_KEY"
        )
        if credentials["api_key"]:
            origins["api_key"] = "environment"
    bundle = LlmCredentialBundle(**credentials)
    from ultrakb.llm_execution import _SDK_AUTH_PROVIDERS

    missing, capacity_reason = _evaluate_connection_checks(
        model,
        bundle,
        effective,
        tokenizer_snapshot=values.get("tokenizer_asset"),
    )
    sources = {"model": values["sources"].get("model", "default"), **origins}
    generation = effective.get("role_generation") or {}
    # SDK/workload credentials are part of the actual connection as well. The
    # captured environment is included privately, so rotations cannot reuse a pass.
    auth = {
        name: value
        for name, value in environment.items()
        if any(
            part in name.upper() for part in ("API_KEY", "TOKEN", "SECRET", "CREDENTIAL", "AWS_")
        )
    }
    state_dir = Path(values.get("global_config_dir") or config.GLOBAL_CONFIG_DIR)
    material = {
        "version": 1,
        "model": model,
        "credentials": credentials,
        "generation": generation,
        "sdk_auth": auth if provider in _SDK_AUTH_PROVIDERS else {},
    }
    # Provenance explains a setting; it does not change the connection being
    # tested. Identical explicit and inherited values must reuse the same proof.
    identity = _identity(material, state_dir, create=create_identity)
    legacy_identity = (
        _identity({**material, "sources": sources}, state_dir, create=create_identity)
        if identity
        else None
    )
    return Connection(
        model,
        bundle,
        generation,
        sources,
        identity,
        missing,
        state_dir,
        legacy_identity,
        capacity_reason=capacity_reason,
    )


def capture_connection(kb_dir: Path | None = None, *, create_identity: bool = True) -> Connection:
    with nullcontext():
        if kb_dir:
            from ultrakb.storage.database import open_database

            from .execution_configuration import capture_storage_config

            with open_database(kb_dir, read_only=True) as db:
                identity = db.identity
            return connection_from_snapshot(
                capture_storage_config(kb_dir, identity),
                create_identity=create_identity,
            )
        from dotenv import dotenv_values

        global_env_path = config.GLOBAL_CONFIG_DIR / ".env"
        needs_lock = (
            config.GLOBAL_CONFIG_PATH.exists()
            or global_env_path.exists()
            or config._has_global_config_recovery_state()
        )
        lock_cm = config._with_global_config_lock() if needs_lock else nullcontext()
        with lock_cm:
            global_values = config._load_global_config_unlocked() if needs_lock else {}
            effective = dict(config.DEFAULT_CONFIG)
            sources = {key: "default" for key in config.GLOBAL_SCALAR_KEYS}
            for key in config.GLOBAL_SCALAR_KEYS:
                if global_values.get(key) is not None:
                    effective[key], sources[key] = global_values[key], "global"
            if global_values.get("validation_mode") is not None:
                effective["validation_mode"] = global_values["validation_mode"]
            if isinstance(global_values.get("validation_policy"), dict):
                effective["validation_policy"] = dict(global_values["validation_policy"])
            effective["validation_mode"] = config.resolve_validation_mode(effective).value
            bundle, origins = config.resolve_connection_credentials(model=effective["model"])
            environment = dict(os.environ)
            if global_env_path.exists():
                for key, value in dotenv_values(global_env_path).items():
                    if value and not environment.get(key):
                        environment[key] = value
            from ultrakb.config_snapshot import bind_model_environment

            bind_model_environment(
                environment,
                effective["model"],
                bundle,
                replace_missing=origins["api_key"] == "global",
            )
            return _from_values(
                {
                    "effective": effective,
                    "credentials": asdict(bundle),
                    "credential_sources": origins,
                    "sources": sources,
                    "environment": environment,
                },
                create_identity=create_identity,
            )


def _record_path(connection: Connection) -> Path:
    return connection.state_dir / "connections" / f"{connection.identity}.json"


def _read_record(connection: Connection) -> dict:
    if not connection.identity:
        return {}
    path = _record_path(connection)
    legacy = (
        connection.state_dir / "connections" / f"{connection.legacy_identity}.json"
        if connection.legacy_identity
        else None
    )
    source = path if path.is_file() else legacy
    if (
        source is None or not source.is_file()
    ) and connection.state_dir == config.GLOBAL_CONFIG_DIR:
        # Existing installations may have tested the global connection before
        # adding identical KB overrides. Reuse that old proof during migration.
        global_connection = capture_connection(create_identity=False)
        if global_connection.identity == connection.identity and global_connection.legacy_identity:
            source = (
                connection.state_dir / "connections" / f"{global_connection.legacy_identity}.json"
            )
    if source is None or not source.is_file():
        return {}
    try:
        record = _VerificationRecord.model_validate_json(source.read_text()).model_dump(
            mode="json", exclude_none=True
        )
        if source != path and record["state"] == "passed":
            atomic_write_json(path, record)
        return record
    except (ValueError, OSError):
        return {}


def connection_state(connection: Connection) -> ConnectionState:
    if connection.missing:
        return ConnectionState(
            "missing", connection.model, "；".join(connection.missing), connection.sources
        )
    connections_dir = connection.state_dir / "connections"
    if not connection.identity or (
        not connections_dir.is_dir()
        and not config._has_global_config_recovery_state(connection.state_dir)
    ):
        record: dict = {}
    else:
        with _connection_lock(connection.state_dir):
            record = _read_record(connection)
    state = record.get("state", "unverified")
    if (
        state == "passed"
        and record.get("capabilities") == list(CAPABILITIES)
        and record.get("tested_at")
    ):
        return ConnectionState(
            state,
            connection.model,
            "连接测试通过。" + (connection.capacity_reason or ""),
            connection.sources,
            record.get("tested_at"),
            CAPABILITIES,
            capacity_ready=connection.capacity_reason is None,
        )
    if state == "passed":
        state = "unverified"
    if state == "testing":
        with _GUARD:
            active = record.get("attempt") in _RUNNING
        if active:
            return ConnectionState(
                state, connection.model, "正在测试文本与工具调用…", connection.sources
            )
        state = "unverified"
    return ConnectionState(
        state,
        connection.model,
        failure_for_code(record.get("code")).message
        if state in {"failed", "unverified"} and record.get("code")
        else "已保存，尚未验证。请主动测试连接。",
        connection.sources,
        code=record.get("code"),
        capacity_ready=connection.capacity_reason is None,
    )


def read_connection_state(kb_dir: Path | None = None) -> ConnectionState:
    return connection_state(capture_connection(kb_dir, create_identity=False))


class ConnectionRequired(ValueError):
    """A desktop operation needs setup for its actual leased configuration."""


def require_verified_connection(
    snapshot: ConfigSnapshot,
    *,
    policy: ValidationMode | str | None = None,
) -> DiagnosticItem | None:
    effective = snapshot.values().get("effective", {})
    mode = (
        parse_validation_mode(policy)
        if policy is not None
        else parse_validation_mode(
            effective.get("validation_mode"), default=DEFAULT_VALIDATION_MODE
        )
    )
    state = connection_state(connection_from_snapshot(snapshot))
    if state.state == "passed":
        return None
    if mode is ValidationMode.STRICT or state.state == "missing":
        raise ConnectionRequired(
            state.message
            if state.state == "missing"
            else "实际连接尚未验证或已改变；请完成设置并重新提交原操作。"
        )
    diagnostic = DiagnosticItem(
        code="connection_unverified",
        severity=ValidationSeverity.SOFT_WARNING,
        stage=PipelineStage.ACQUIRING.value,
        message=f"模型连接（{state.model}）尚未完成连通探针，宽松模式下仅发软告警并继续执行",
        repair_action=None,
        recoverable=False,
        suggested_action=SuggestedAction.NONE.value,
    )
    logger.warning("Proceeding with unverified model connection in lenient mode: %s", state.model)
    report_compile_issue("connection_unverified")
    report_diagnostic(diagnostic)
    return diagnostic


async def _probe(connection: Connection, cancelled: Callable[[], bool], timeout: float) -> None:
    deadline = time.monotonic() + timeout
    from agents import Agent, ModelSettings, RunConfig, Runner, function_tool

    from ultrakb.agent.managed_model import ManagedAgentModel
    from ultrakb.llm_execution import (
        CompletionExecutor,
        ModelCallPolicy,
        RoleBindings,
        ensure_llm_runtime_configured,
    )

    ensure_llm_runtime_configured()

    called = []

    @function_tool
    def connection_check(value: str) -> str:
        """Echo the synthetic connection-check marker; never reads any user data."""
        if value != "ultrakb-connection-check":
            raise ConnectionCapabilityError("Unexpected synthetic marker")
        called.append(value)
        return "OK"

    generation = dict(connection.generation)
    answer = dict(generation.get("answer") or {})
    answer["max_tokens"] = min(answer.get("max_tokens", 512), 512)
    generation["answer"] = answer
    policy = ModelCallPolicy(
        max_calls=2, concurrency=1, retries=0, cancelled=cancelled, deadline=deadline
    )
    policy.check()
    executor = CompletionExecutor(
        RoleBindings(
            connection.model,
            replace(
                connection.credentials,
                timeout=min(connection.credentials.timeout or timeout, timeout),
            ),
            generation=generation,
        ),
        policy,
    )
    model = ManagedAgentModel(executor)
    agent = Agent(
        name="connection-check",
        instructions="Call connection_check exactly once with value 'ultrakb-connection-check'. "
        "After receiving its result, reply with OK. This is synthetic connection testing.",
        model=model,
        tools=[connection_check],
        model_settings=ModelSettings(
            max_tokens=512, parallel_tool_calls=False, retry=model.retry_settings()
        ),
    )
    with executor.activate():
        result = await Runner.run(
            agent,
            "Test this synthetic connection.",
            max_turns=2,
            run_config=RunConfig(tracing_disabled=True),
        )
    executor.policy.check()
    if called != ["ultrakb-connection-check"] or not str(result.final_output or "").strip():
        raise ConnectionCapabilityError("Text and tool round trip were not completed")


def _build_draft_connection(
    kb_dir: Path | None,
    *,
    model: str | None = None,
    api_key: str | None = None,
    api_base: str | None = None,
    provider_id: str | None = None,
    api_protocol: str | None = None,
) -> Connection:
    """Build an ephemeral in-memory connection merging unsaved draft overrides."""
    base = capture_connection(kb_dir, create_identity=False)
    effective_model = model.strip() if model is not None else base.model
    effective_base = (
        (api_base.strip().rstrip("/") or None)
        if api_base is not None
        else base.credentials.base_url
    )
    model_family = effective_model.partition("/")[0] if "/" in effective_model else "openai"
    base_family = base.model.partition("/")[0] if "/" in base.model else "openai"
    active_binding = (
        provider_id is None
        and (effective_base or "").rstrip("/") == (base.credentials.base_url or "").rstrip("/")
        and model_family == base_family
    )
    effective_key = base.credentials.api_key if active_binding else None
    if provider_id is not None and api_key is None:
        from .provider_credentials import saved_provider_connection

        saved_base, saved_protocol, saved_key = saved_provider_connection(provider_id)
        if effective_base and effective_base == saved_base and api_protocol == saved_protocol:
            effective_key = saved_key or None
    if api_key is not None:
        effective_key = api_key.strip() or None
    bundle = replace(
        base.credentials,
        api_key=effective_key,
        base_url=effective_base,
        extra_headers=base.credentials.extra_headers if active_binding else {},
    )
    sources = dict(base.sources)
    if model is not None:
        sources["model"] = "draft"
    if api_key is not None:
        sources["api_key"] = "draft" if effective_key else "unset"
    elif not active_binding:
        sources["api_key"] = "global" if effective_key else "unset"
    if api_base is not None:
        sources["openai_api_base"] = "draft" if effective_base else "unset"
    effective_cfg = dict(config.DEFAULT_CONFIG)
    if kb_dir is not None:
        effective_cfg, _ = config.resolve_effective_config(kb_dir)
    else:
        global_cfg = config.load_global_config()
        effective_cfg.update({k: v for k, v in global_cfg.items() if v is not None})
    effective_cfg["model"] = effective_model
    missing, capacity_reason = _evaluate_connection_checks(
        effective_model,
        bundle,
        effective_cfg,
    )
    return Connection(
        model=effective_model,
        credentials=bundle,
        generation=base.generation,
        sources=sources,
        identity="",
        missing=missing,
        state_dir=base.state_dir,
        legacy_identity=None,
        capacity_reason=capacity_reason,
    )


def verify_model_connection(
    kb_dir: Path | None = None,
    *,
    cancelled: Callable[[], bool] = lambda: False,
    timeout: float = 20,
    model: str | None = None,
    api_key: str | None = None,
    api_base: str | None = None,
    provider_id: str | None = None,
    api_protocol: str | None = None,
) -> ConnectionState:
    """Capture once, test with bounded synthetic input, then compare current settings.

    When any unsaved draft field (``model``, ``api_key``, or ``api_base``) is supplied,
    runs an ephemeral in-memory probe without writing config, credentials, or
    verification records to disk.

    No configuration/global lease is held across the network. A newer attempt or
    changed connection cannot be marked passed by this attempt's late result.
    """
    if not 0 < timeout <= 60:
        raise ValueError("Connection test timeout must be between 0 and 60 seconds")
    if any(value is not None for value in (model, api_key, api_base, provider_id)):
        draft = _build_draft_connection(
            kb_dir,
            model=model,
            api_key=api_key,
            api_base=api_base,
            provider_id=provider_id,
            api_protocol=api_protocol,
        )
        if draft.missing:
            return ConnectionState("missing", draft.model, "；".join(draft.missing), draft.sources)
        from ultrakb.model_log_secrets import redact_model_logs

        try:
            with redact_model_logs(draft.credentials):
                asyncio.run(_probe(draft, cancelled, timeout))
            if cancelled():
                return ConnectionState(
                    "unverified",
                    draft.model,
                    "测试已取消；已保存的设置保留。",
                    draft.sources,
                    code="cancelled",
                    capacity_ready=draft.capacity_reason is None,
                )
            return ConnectionState(
                "passed",
                draft.model,
                "连接测试通过。" + (draft.capacity_reason or ""),
                draft.sources,
                datetime.now(timezone.utc).isoformat(),
                CAPABILITIES,
                capacity_ready=draft.capacity_reason is None,
            )
        except Exception as error:
            failure = connection_failure(error)
            return ConnectionState(
                "unverified" if failure.code == "cancelled" else "failed",
                draft.model,
                failure.message,
                draft.sources,
                code=failure.code,
                capacity_ready=draft.capacity_reason is None,
            )
    connection = capture_connection(kb_dir)
    if connection.missing:
        return connection_state(connection)
    attempt = uuid4().hex
    record = {"version": 1, "state": "testing", "attempt": attempt}
    with config._with_global_config_lock():
        previous = _read_record(connection)
        with _GUARD:
            if previous.get("state") == "testing" and previous.get("attempt") in _RUNNING:
                return ConnectionState(
                    "testing",
                    connection.model,
                    "当前连接已有测试正在进行，请稍后查看结果。",
                    connection.sources,
                )
            _RUNNING.add(attempt)
        try:
            atomic_write_json(_record_path(connection), record)
        except BaseException:
            with _GUARD:
                _RUNNING.discard(attempt)
            raise
    try:
        try:
            from ultrakb.model_log_secrets import redact_model_logs

            with redact_model_logs(connection.credentials):
                asyncio.run(_probe(connection, cancelled, timeout))
            record.update(
                state="passed",
                capabilities=list(CAPABILITIES),
                tested_at=datetime.now(timezone.utc).isoformat(),
            )
        except Exception as error:
            failure = connection_failure(error)
            record.update(
                state="unverified" if failure.code == "cancelled" else "failed",
                message=failure.message,
                code=failure.code,
            )
        with config._with_global_config_lock():
            if _read_record(connection).get("attempt") == attempt:
                if cancelled():
                    record.update(
                        state="unverified",
                        code="cancelled",
                        message="测试已取消；已保存的设置保留。",
                    )
                atomic_write_json(_record_path(connection), record)
        current = capture_connection(kb_dir)
        if current.identity != connection.identity:
            return ConnectionState(
                "unverified",
                current.model,
                "测试期间连接发生变化，请测试当前配置。",
                current.sources,
                code="changed",
            )
        return connection_state(current)
    finally:
        with _GUARD:
            _RUNNING.discard(attempt)
