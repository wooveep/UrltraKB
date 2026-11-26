"""Task-owned model bindings, atomic limits and completion execution.

Algorithms send content through a role fixed by their adapter. Only this module
turns the frozen credential bundle into transport options; none are persisted.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Iterator

from ultrakb.adaptive_concurrency import AdaptiveConcurrencyGate, is_rate_limit_error
from ultrakb.config import LlmCredentialBundle
from ultrakb.llm_usage import UsageScope, active_scope
from ultrakb.llm_usage_transport import observe_model_call
from ultrakb.locks import LockCancelled
from ultrakb.model_timing import ModelSlot
from ultrakb.model_tokenizer import ContextCapacityError, TokenMeasure

if TYPE_CHECKING:
    from ultrakb.llm_bindings import RoleBindings

ROLES = frozenset(
    {
        "compile",
        "document_index",
        "conversation_index",
        "conversation_retrieval",
        "knowledge_retrieval",
        "answer",
        "vision",
    }
)
_SDK_AUTH_PROVIDERS = frozenset(
    {
        "chatgpt",
        "github_copilot",
        "bedrock",
        "bedrock_converse",
        "vertex_ai",
        "vertex_ai_beta",
        "sagemaker",
        "ollama",
        "ollama_chat",
    }
)


def __getattr__(name: str) -> Any:
    if name == "RoleBindings":
        from ultrakb.llm_bindings import RoleBindings

        return RoleBindings
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_LITELLM_CONFIGURED = False
_AGENTS_TRACING_CONFIGURED = False
_LLM_INIT_LOCK = threading.Lock()


def ensure_litellm_configured() -> Any:
    """Lazily import ``litellm`` and suppress noisy debug logs once per process."""
    global _LITELLM_CONFIGURED
    import litellm

    if not _LITELLM_CONFIGURED:
        with _LLM_INIT_LOCK:
            if not _LITELLM_CONFIGURED:
                litellm.suppress_debug_info = True
                _LITELLM_CONFIGURED = True
    return litellm


def ensure_agents_tracing_disabled() -> None:
    """Lazily disable OpenAI Agents SDK tracing once per process."""
    global _AGENTS_TRACING_CONFIGURED
    if not _AGENTS_TRACING_CONFIGURED:
        with _LLM_INIT_LOCK:
            if not _AGENTS_TRACING_CONFIGURED:
                from agents import set_tracing_disabled

                set_tracing_disabled(True)
                _AGENTS_TRACING_CONFIGURED = True


def ensure_llm_runtime_configured() -> Any:
    """Idempotently initialize LiteLLM and Agents SDK defaults on first LLM use."""
    litellm = ensure_litellm_configured()
    ensure_agents_tracing_disabled()
    return litellm


_GENERATION = frozenset(
    {
        "temperature",
        "top_p",
        "max_tokens",
        "max_completion_tokens",
        "response_format",
        "stop",
        "seed",
        "parallel_tool_calls",
        "tool_choice",
        "reasoning_effort",
        "thinking",
        "drop_params",
    }
)


class StageBudgetExceeded(RuntimeError):
    """A bounded indexing/retrieval stage stops; the answer may use remaining task sends."""


class AnswerReserveReached(StageBudgetExceeded):
    """Only the protected final-answer send remains; ordinary tools must stop."""


class ModelBudgetExceeded(RuntimeError):
    """No more requests may be sent during this execution."""


class ModelDeadlineExceeded(TimeoutError):
    """The task deadline expired; late model results cannot be published."""


@dataclass(frozen=True)
class ModelCallPolicy:
    max_calls: int | None = None  # None lets document work determine the total sends.
    concurrency: int = 5
    retries: int = 2
    backoff: float = 0.25
    deadline: float | None = None  # monotonic; shared across retries and roles
    cancelled: Callable[[], bool] = field(default=lambda: False, repr=False, compare=False)
    retrieval_tokens: int = 1024
    retrieval_repair_tokens: int = 8192
    retrieval_repairs: int = 2
    compile_reserve_calls: int = 3  # Overview, plan and one bounded plan correction.
    compile_repair_calls: int = 1

    def __post_init__(self):
        if self.max_calls is not None and (type(self.max_calls) is not int or self.max_calls < 0):
            raise ValueError("max_calls must be None or an integer >= 0")
        if type(self.retrieval_tokens) is not int or self.retrieval_tokens not in (
            1024,
            2048,
            4096,
        ):
            raise ValueError("retrieval_tokens must be 1024, 2048 or 4096")
        if type(self.retrieval_repair_tokens) is not int or not (
            self.retrieval_tokens <= self.retrieval_repair_tokens <= 8192
        ):
            raise ValueError("retrieval_repair_tokens must be within initial tokens and 8192")
        if type(self.retrieval_repairs) is not int or not 0 <= self.retrieval_repairs <= 2:
            raise ValueError("retrieval_repairs must be between 0 and 2 per question")
        for name, minimum in (
            ("concurrency", 1),
            ("retries", 0),
            ("compile_reserve_calls", 2),
            ("compile_repair_calls", 0),
        ):
            value = getattr(self, name)
            if type(value) is not int or value < minimum:
                raise ValueError(f"{name} must be an integer >= {minimum}")
        if (
            type(self.backoff) not in (int, float)
            or not math.isfinite(self.backoff)
            or self.backoff < 0
        ):
            raise ValueError("backoff must be nonnegative")
        if self.deadline is not None and (
            type(self.deadline) not in (int, float) or not math.isfinite(self.deadline)
        ):
            raise ValueError("deadline must be finite")

    def check(self) -> None:
        if self.cancelled():
            raise LockCancelled("Model execution was stopped")
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ModelDeadlineExceeded("Model execution deadline expired")

    def retryable(self, error: BaseException) -> bool:
        from litellm.exceptions import APIConnectionError, RateLimitError, Timeout

        return isinstance(error, (RateLimitError, Timeout, APIConnectionError)) or (
            isinstance(getattr(error, "status_code", None), int) and 500 <= error.status_code < 600  # type: ignore[attr-defined]
        )


@dataclass(frozen=True, init=False)
class ModelRequest:
    operation: str
    stage: str
    prompt_version: str
    parent_call_id: str | None
    _payload: str = field(repr=False)

    def __init__(
        self,
        messages: list[dict],
        *,
        operation: str,
        stage: str,
        prompt_version: str = "1",
        parent_call_id: str | None = None,
        tools: list[dict] | None = None,
        generation_options: dict | None = None,
        cache_segments: list[int] | None = None,
    ):
        options = dict(generation_options or {})
        if options.keys() - _GENERATION:
            raise ValueError(
                "Unpermitted generation options: " + ", ".join(sorted(options.keys() - _GENERATION))
            )
        if (
            not isinstance(messages, list)
            or not messages
            or any(
                not isinstance(m, dict)
                or m.get("role") not in {"system", "developer", "user", "assistant", "tool"}
                for m in messages
            )
        ):
            raise ValueError("Model messages must have valid roles")
        if {"max_tokens", "max_completion_tokens"} <= options.keys():
            raise ValueError("Specify only one output token limit")
        for name in ("max_tokens", "max_completion_tokens"):
            if name in options and (type(options[name]) is not int or options[name] <= 0):
                raise ValueError(f"Invalid generation option: {name}")
        for name, limit in (("temperature", 2), ("top_p", 1)):
            if name in options and (
                type(options[name]) not in (int, float) or not 0 <= options[name] <= limit
            ):
                raise ValueError(f"Invalid generation option: {name}")
        if "seed" in options and type(options["seed"]) is not int:
            raise ValueError("Invalid generation option: seed")
        if "reasoning_effort" in options and (
            not isinstance(options["reasoning_effort"], str)
            or options["reasoning_effort"]
            not in {"none", "minimal", "low", "medium", "high", "xhigh"}
        ):
            raise ValueError("Invalid generation option: reasoning_effort")
        for name in ("parallel_tool_calls", "drop_params"):
            if name in options and type(options[name]) is not bool:
                raise ValueError(f"Invalid generation option: {name}")
        if "response_format" in options:
            value = options["response_format"]
            if not isinstance(value, dict) or value.get("type") not in {
                "text",
                "json_object",
                "json_schema",
            }:
                raise ValueError("Invalid generation option: response_format")
        if tools is not None and (
            not isinstance(tools, list)
            or any(
                not isinstance(tool, dict)
                or tool.get("type") != "function"
                or not isinstance(tool.get("function"), dict)
                or not isinstance(tool["function"].get("name"), str)
                for tool in tools
            )
        ):
            raise ValueError("Tools must be function definitions")
        segments = list(cache_segments or [])
        if any(type(i) is not int or i < 0 or i >= len(messages) for i in segments):
            raise ValueError("Cache segments must identify request messages")
        for name, value in (
            ("operation", operation),
            ("stage", stage),
            ("prompt_version", prompt_version),
        ):
            if not isinstance(value, str) or not value:
                raise ValueError(f"{name} must be nonempty")
            object.__setattr__(self, name, value)
        object.__setattr__(self, "parent_call_id", parent_call_id)
        object.__setattr__(
            self,
            "_payload",
            json.dumps(
                {
                    "messages": messages,
                    "tools": tools,
                    "options": options,
                    "cache_segments": segments,
                }
            ),
        )

    def payload(self) -> dict:
        return json.loads(self._payload)


@dataclass(frozen=True)
class CompletionResult:
    text: str
    tool_calls: tuple[Any, ...]
    finish_reason: str | None
    usage: Any
    raw_usage_available: bool
    request_id: str
    logical_call_id: str
    response: Any = field(repr=False, compare=False)


class CompletionExecutor:
    def __init__(
        self,
        bindings: RoleBindings,
        policy: ModelCallPolicy | None = None,
        *,
        scope: UsageScope | None = None,
    ):
        self.bindings = bindings
        self.model_errors: list[BaseException] = []
        base_policy = policy or ModelCallPolicy()
        self._stop_requested = threading.Event()
        self.policy = replace(
            base_policy,
            cancelled=lambda: (self._stop_requested.is_set() or base_policy.cancelled()),
        )
        self.scope = scope or active_scope()
        self._guard = threading.Lock()
        from ultrakb.execution_budget import TaskBudget
        from ultrakb.image_delivery import ImageDeliveries

        self.budget = TaskBudget(self.policy)
        self.image_deliveries = ImageDeliveries()
        self.request_cache: dict[str, Any] = {}
        self.question_capacity: TokenMeasure | None = None
        self.compile_capacity: TokenMeasure | None = None
        self.index_capacity_policy: dict | None = None
        self.request_measures: dict = {}
        self._answer_input_tokens = 0
        self._tool_output_tokens = 0
        self._retrieval_slots = threading.BoundedSemaphore(1)
        self._slots = AdaptiveConcurrencyGate(self.policy.concurrency)
        identity = {
            **bindings.public_identity(),
            "policy": {
                name: getattr(self.policy, name)
                for name in (
                    "max_calls",
                    "concurrency",
                    "retries",
                    "backoff",
                    "retrieval_tokens",
                    "retrieval_repair_tokens",
                    "retrieval_repairs",
                    "compile_reserve_calls",
                    "compile_repair_calls",
                )
            },
        }
        self.fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()

    @property
    def calls(self) -> int:
        return self.budget.snapshot()["used"]

    def begin_question(self) -> None:
        """Renew stage allowances while preserving the task's total budget and deadline."""
        self.policy.check()
        from ultrakb.image_delivery import ImageDeliveries

        with self._guard:
            self.budget.reset_question()
            self.request_cache.clear()
            self.image_deliveries = ImageDeliveries()
            self.question_capacity = None
            self._answer_input_tokens = self._tool_output_tokens = 0
            self._answer_input_limit = None

    def cancel(self) -> None:
        self._stop_requested.set()

    def check_capacity_input(self, payload, *, role="answer", limit=None) -> None:
        from ultrakb.llm_images import require_text_input

        require_text_input(payload)
        measure = self.question_capacity
        tokens = measure.payload_tokens(payload) if measure is not None else 0
        if role == "answer":
            with self._guard:
                self._answer_input_tokens, self._tool_output_tokens = tokens, 0
                self._answer_input_limit = limit
        if measure is not None and tokens > (measure.input_limit if limit is None else limit):
            message = (
                "Prepared model input exceeds the captured capacity; current input is retained"
            )
            if role == "answer":
                raise ContextCapacityError(message)
            raise ValueError(message)  # An index/search may retain limited coverage.

    def reserve_tool_output(self, payload, *, minimum_tokens: int) -> bool:
        """All outputs in one tool turn share the remaining answer input capacity."""
        measure = self.question_capacity
        if measure is None:
            return True
        tokens = max(minimum_tokens, measure.payload_tokens(payload) + 512)
        with self._guard:
            limit = getattr(self, "_answer_input_limit", None) or measure.input_limit
            if self._answer_input_tokens + self._tool_output_tokens + tokens > limit:
                return False
            self._tool_output_tokens += tokens
        return True

    @property
    def stage_calls(self) -> dict[str, int]:
        return self.budget.snapshot()["stages"]

    @contextmanager
    def retrieval_slot(self):
        while not self._retrieval_slots.acquire(blocking=False):
            self.policy.check()
            time.sleep(0.01)
        try:
            self.policy.check()
            yield
        finally:
            self._retrieval_slots.release()

    def reserve(self, role: str = "answer") -> None:
        self.budget.sent(self.budget.acquire(role))

    def allow_retrieval_repair(self) -> bool:
        """Reserve one logical repair; actual sends still use reserve/transport accounting."""
        self.policy.check()
        with self._guard:
            if self.policy.max_calls is not None and self.calls >= self.policy.max_calls:
                raise ModelBudgetExceeded("Model request budget exhausted")
            repairs = self.request_cache.get("retrieval_repairs", 0)
            if (
                self.stage_calls.get("retrieval", 0) >= 8
                or repairs >= self.policy.retrieval_repairs
            ):
                return False
            self.request_cache["retrieval_repairs"] = repairs + 1
            return True

    @contextmanager
    def activate(self) -> Iterator[CompletionExecutor]:
        token = _ACTIVE.set(self)
        try:
            yield self
        finally:
            _ACTIVE.reset(token)

    def prepare_request(self, role: str, request: ModelRequest) -> dict:
        """Assemble the complete SDK input without admitting or sending a call.

        Capacity planners use this same seam as transport. Credentials stay in
        memory; only the credential-free input projection may be persisted.
        """
        from ultrakb.llm_request_options import prepare_request

        kwargs = prepare_request(self.bindings, self.policy, role, request)
        measure = self.request_measure(role)
        if measure and measure.policy.get("context_window_tokens"):
            if not any(k in kwargs for k in ("max_tokens", "max_completion_tokens")):
                reserve = measure.policy.get("output_reserve_tokens")
                if reserve:
                    kwargs["max_tokens"] = reserve
        return kwargs

    def request_measure(self, role):
        if role == "vision":
            return self.request_measures.get(role)
        if role == "document_index" and self.index_capacity_policy is not None:
            return TokenMeasure(self.index_capacity_policy)
        if role == "compile":
            return self.compile_capacity
        return self.request_measures.get(role) or self.question_capacity

    def _kwargs(self, role: str, request: ModelRequest) -> dict:
        kwargs = self.prepare_request(role, request)
        measure = self.request_measure(role)
        if measure is not None:
            from ultrakb.execution_capacity import request_input, require_request_capacity
            from ultrakb.request_budget import input_limit

            require_request_capacity(measure, kwargs, operation=role)
            if role == "answer":
                self.check_capacity_input(request_input(kwargs), limit=input_limit(measure, kwargs))
        return kwargs

    @contextmanager
    def attempt(self, role: str, request: ModelRequest, logical_id: str):
        scope = active_scope() or self.scope
        if scope and self.scope and scope.kb_dir != self.scope.kb_dir:
            raise ValueError("Model execution belongs to another knowledge base")
        admission = self.budget.acquire(role)
        try:
            with self._observe_attempt(role, request, logical_id, scope, admission) as observed:
                yield observed
        finally:
            self.budget.abandon(admission)

    @contextmanager
    def _observe_attempt(self, role, request, logical_id, scope, admission):
        from litellm._urltrakb_auth import authentication_scope

        with (
            authentication_scope() as authentication,
            observe_model_call(
                self.bindings.model(role),
                request.operation + "." + request.stage,
                scope=scope,
                logical_call_id=logical_id,
                parent_call_id=request.parent_call_id,
                operation=request.operation,
                prompt_version=request.prompt_version,
                fingerprint=self.fingerprint,
                before_send=lambda count: (
                    self.reserve(role) if count else self.budget.sent(admission)
                ),
                validate_credentials=lambda headers: self.bindings.validate_request_credentials(
                    role, headers, selected_auth=authentication.kind
                ),
            ) as observed,
        ):
            yield observed

    def _result(self, response, observed, logical_id: str, on_response=None) -> CompletionResult:
        from ultrakb.summary_delivery import preserve_responses_status

        if observed is not None:
            observed.finish(response)
            preserve_responses_status(response, observed.native_response_status)
        if on_response is not None:
            on_response(response)
        self.policy.check()  # Retain spent usage, then discard a late result.
        choice = response.choices[0]
        content = choice.message.content or ""
        if isinstance(content, list):
            content = "\n".join(
                block.get("text", "") for block in content if block.get("type") == "text"
            )
        usage = getattr(response, "usage", None)
        return CompletionResult(
            content,
            tuple(getattr(choice.message, "tool_calls", None) or ()),
            getattr(choice, "finish_reason", None),
            usage,
            observed.raw_usage_available
            if observed and observed.raw_usage_available is not None
            else usage is not None,
            observed.first_id if observed else uuid.uuid4().hex,
            logical_id,
            response,
        )

    def _delay(self, retry: int) -> float:
        return min(self.policy.backoff * 2**retry, 10)

    def complete(
        self, role: str, request: ModelRequest, *, on_response=None, logical_id: str | None = None
    ) -> CompletionResult:
        self.policy.check()
        from ultrakb.request_budget import PreparedRequest

        litellm = ensure_litellm_configured()
        prepared = PreparedRequest.capture(self._kwargs(role, request))
        logical_id = logical_id or uuid.uuid4().hex
        with ModelSlot(self, request, logical_id):
            for retry in range(self.policy.retries + 1):
                self.policy.check()
                try:
                    with self.attempt(role, request, logical_id) as observed:
                        response = litellm.completion(**prepared.kwargs(self.policy))
                        self._slots.on_success()
                        return self._result(response, observed, logical_id, on_response)
                except Exception as exc:
                    self.model_errors.append(exc)
                    rate_limited, retry_after = is_rate_limit_error(exc)
                    if rate_limited:
                        self._slots.on_rate_limit(retry_after)
                    self.policy.check()
                    if (
                        retry == self.policy.retries
                        or not self.policy.retryable(exc)
                        or (observed is not None and not observed.sent_ids)
                    ):
                        raise
                until = time.monotonic() + self._delay(retry)
                while time.monotonic() < until:
                    self.policy.check()
                    time.sleep(min(0.05, max(0, until - time.monotonic())))
            raise AssertionError("Unreachable retry state")

    async def wait_response(self, awaitable, *, on_response=None):
        async def receive():
            result = await awaitable
            if on_response is not None:
                on_response(result)
            return result

        task = asyncio.create_task(receive())
        try:
            while not task.done():
                self.policy.check()
                await asyncio.wait({task}, timeout=0.05)
            return await task
        finally:
            if not task.done():
                from ultrakb.llm_usage_transport import settle_received

                if on_response is None:
                    task.cancel()
                await settle_received(task)

    async def acomplete(
        self, role: str, request: ModelRequest, *, on_response=None
    ) -> CompletionResult:
        self.policy.check()
        from ultrakb.request_budget import PreparedRequest

        litellm = ensure_litellm_configured()
        prepared = PreparedRequest.capture(self._kwargs(role, request))
        logical_id = uuid.uuid4().hex
        async with ModelSlot(self, request, logical_id):
            for retry in range(self.policy.retries + 1):
                self.policy.check()
                try:
                    with self.attempt(role, request, logical_id) as observed:
                        response = await self.wait_response(
                            litellm.acompletion(**prepared.kwargs(self.policy)),
                            on_response=on_response,
                        )
                        self._slots.on_success()
                        return self._result(response, observed, logical_id)
                except Exception as exc:
                    self.model_errors.append(exc)
                    rate_limited, retry_after = is_rate_limit_error(exc)
                    if rate_limited:
                        self._slots.on_rate_limit(retry_after)
                    self.policy.check()
                    if (
                        retry == self.policy.retries
                        or not self.policy.retryable(exc)
                        or (observed is not None and not observed.sent_ids)
                    ):
                        raise
                until = time.monotonic() + self._delay(retry)
                while time.monotonic() < until:
                    self.policy.check()
                    await asyncio.sleep(min(0.05, max(0, until - time.monotonic())))
            raise AssertionError("Unreachable retry state")


_ACTIVE: ContextVar[CompletionExecutor | None] = ContextVar("ultrakb_model_executor", default=None)


def active_executor() -> CompletionExecutor | None:
    return _ACTIVE.get()


def check_model_stop() -> None:
    if executor := active_executor():
        executor.policy.check()


def raise_if_terminal(error: BaseException) -> None:
    import litellm

    if isinstance(
        error,
        (
            LockCancelled,
            asyncio.CancelledError,
            ModelBudgetExceeded,
            ModelDeadlineExceeded,
            litellm.AuthenticationError,
            litellm.BadRequestError,
            ContextCapacityError,
        ),
    ):
        raise error


def executor_from_snapshot(snapshot, cancelled: Callable[[], bool], *, recognition=False):
    values = snapshot.values()
    config = values["effective"]
    from ultrakb.config_validation import validate_model_policy

    options = validate_model_policy(config)
    deadline_seconds = options.pop("deadline_seconds", None)
    if recognition:
        from ultrakb.recognition_config import settings_from_values

        rec_settings = settings_from_values(config)
        if rec_settings.ocr != "off" or rec_settings.vision:
            deadline_seconds = min(deadline_seconds or float("inf"), rec_settings.max_seconds)
    policy = ModelCallPolicy(
        **options,
        cancelled=cancelled,
        deadline=time.monotonic() + deadline_seconds if deadline_seconds is not None else None,
    )
    credentials = dict(values["credentials"])
    if credentials["api_key"] is None:
        provider = config["model"].split("/", 1)[0].upper() if "/" in config["model"] else "OPENAI"
        environment = values.get("environment", {})
        credentials["api_key"] = environment.get(provider + "_API_KEY") or environment.get(
            "OPENAI_API_KEY"
        )
    from ultrakb.agent.answer_style import merge_answer_role_generation
    from ultrakb.llm_bindings import RoleBindings

    bindings = RoleBindings(
        config["model"],
        LlmCredentialBundle(**credentials),
        index_model=config.get("index_model"),
        conversation_model=config.get("conversation_model"),
        retrieval_model=config.get("retrieval_model"),
        model_table=values.get("model_table"),
        generation=merge_answer_role_generation(config),
        vision_model=values.get("recognition_connections", {}).get("vision_model"),
        vision_bundle=LlmCredentialBundle(**values["recognition_connections"]["vision"])
        if values.get("recognition_connections", {}).get("vision")
        else None,
        vision_verified=values.get("recognition_connections", {}).get("vision_verified", False),
    )
    from ultrakb.execution_capacity import captured_capacity_policy, compile_measure

    executor = CompletionExecutor(bindings, policy)
    if recognition and not bindings.configured("compile"):
        return executor
    executor.compile_capacity = compile_measure(snapshot, bindings.model("compile"))
    executor.index_capacity_policy = captured_capacity_policy(
        snapshot, bindings.model("document_index")
    )
    for role in ROLES - {"compile", "document_index", "vision"}:
        role_capacity = captured_capacity_policy(snapshot, bindings.model(role))
        if not role_capacity["unknown_reason"]:
            executor.request_measures[role] = TokenMeasure(role_capacity)
    return executor


def compiler_executor(model: str, bundle, options: dict) -> CompletionExecutor:
    """Direct legacy calls capture once; application calls use their task binding."""
    if executor := active_executor():
        return executor
    from ultrakb.llm_bindings import RoleBindings
    from ultrakb.llm_runtime import get_extra_headers, get_timeout

    bundle = bundle or LlmCredentialBundle(extra_headers=get_extra_headers(), timeout=get_timeout())
    values = asdict(bundle)
    for name in ("api_key", "base_url", "timeout", "extra_headers"):
        if name in options:
            values[name] = options.pop(name)
    return CompletionExecutor(RoleBindings(model, LlmCredentialBundle(**values)))
