"""Plan with the sender's complete SDK input and the execution's frozen measure."""

from __future__ import annotations

from ultrakb.compilation_report import (
    active_validation_mode,
    report_compile_issue,
    report_diagnostic,
)
from ultrakb.execution_capacity import capacity_policy, request_input
from ultrakb.llm_execution import CompletionExecutor, ModelRequest, RoleBindings, active_executor
from ultrakb.model_tokenizer import TokenMeasure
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


def conservative_compile_measure(
    model: str,
    *,
    context_window: int = DEFAULT_CONSERVATIVE_CONTEXT_WINDOW,
) -> TokenMeasure:
    """Build a conservative fallback TokenMeasure for unknown custom endpoints."""
    window = max(4096, int(context_window))
    output_reserve = min(4096, max(1024, window // 8))
    input_limit = max(1024, window - output_reserve)
    base_policy = {
        "model": model,
        "measurement_model": "gpt-4",
        "input_limit": input_limit,
        "output_reserve_tokens": output_reserve,
        "context_window_tokens": window,
        "source": "conservative_default",
        "unknown_reason": None,
        "catalog_fingerprint": "conservative-default-v1",
        "tokenizer_asset": None,
    }
    try:
        return TokenMeasure(base_policy)
    except Exception:
        return TokenMeasure({**base_policy, "measurement_unit": "token_upper_bound"})


def _emit_capacity_fallback_warning(model: str, context_window: int, reason: str | None) -> None:
    report_compile_issue("capacity_conservative_default")
    detail = f"（原因：{reason}）" if reason else ""
    report_diagnostic(
        DiagnosticItem(
            code="capacity_conservative_default",
            severity=ValidationSeverity.SOFT_WARNING,
            stage=PipelineStage.COMPILING_SUMMARY.value,
            message=(
                f"模型 {model} 上下文容量未知{detail}，"
                f"已按宽松模式回退保守默认窗口（{context_window} tokens）估算"
            ),
            repair_action="conservative_context_window_fallback",
            recoverable=False,
            suggested_action=SuggestedAction.CONFIGURE_CAPACITY.value,
        )
    )


class CompileCapacity:
    def __init__(
        self,
        executor,
        measure,
        *,
        policy: ValidationMode | str | None = None,
        conservative_context_window: int = DEFAULT_CONSERVATIVE_CONTEXT_WINDOW,
    ):
        self.policy = (
            parse_validation_mode(policy)
            if policy is not None
            else active_validation_mode(DEFAULT_VALIDATION_MODE)
        )
        self.conservative_context_window = conservative_context_window
        self.executor = executor
        self.last_failure: dict | None = None
        if measure is None and self.policy is ValidationMode.LENIENT:
            model = executor.bindings.model("compile")
            measure = conservative_compile_measure(
                model, context_window=conservative_context_window
            )
            _emit_capacity_fallback_warning(model, conservative_context_window, None)
        self.measure = measure
        if executor.compile_capacity is None and measure is not None:
            executor.compile_capacity = measure

    def payload(self, messages, options=None):
        from ultrakb.agent.compiler import _prepare_messages

        options = {"response_format": {"type": "json_object"}} if options is None else options
        request = ModelRequest(
            _prepare_messages(self.executor.bindings.model("compile"), messages),
            operation="compile",
            stage="capacity-planning",
            generation_options=options,
        )
        return request_input(self.executor.prepare_request("compile", request))

    def __call__(self, messages, options=None):
        payload = self.payload(messages, options or {"response_format": {"type": "json_object"}})
        if self.measure is None:
            from ultrakb.model_tokenizer import ContextCapacityError

            raise ContextCapacityError("Compile capacity is unknown; configure this connection")
        from ultrakb.request_budget import fits_request

        admitted = fits_request(self.measure, payload)
        if not admitted:
            self.last_failure = self.diagnostic(messages, options, payload=payload)
            from ultrakb.llm_usage import active_scope

            if (scope := active_scope()) and scope.on_event:
                try:
                    scope.on_event({"event": "compile_capacity", "data": self.last_failure})
                except Exception:
                    import logging

                    logging.getLogger(__name__).debug(
                        "Compile capacity diagnostic delivery failed", exc_info=True
                    )
        return admitted

    def diagnostic(self, messages, options=None, *, payload=None):
        """Measure frozen SDK input, without exposing prompt text or credentials."""
        from ultrakb.agent.capacity_diagnostics import request_diagnostic
        from ultrakb.model_tokenizer import ContextCapacityError

        if self.measure is None:
            raise ContextCapacityError("Compile capacity is unknown; configure this connection")
        return request_diagnostic(
            self.payload(messages, options) if payload is None else payload, self.measure
        )


def compile_capacity(
    kb_dir,
    model,
    bundle,
    *,
    policy: ValidationMode | str | None = None,
    conservative_context_window: int | None = None,
):
    from ultrakb.config import LlmCredentialBundle, resolve_effective_config
    from ultrakb.config_state import active_values

    executor = active_executor()
    if executor and executor.compile_capacity is not None:
        return CompileCapacity(executor, executor.compile_capacity, policy=policy)
    captured = active_values(kb_dir)
    config = captured["effective"] if captured else resolve_effective_config(kb_dir)[0]
    mode = (
        parse_validation_mode(policy)
        if policy is not None
        else parse_validation_mode(config.get("validation_mode"), default=DEFAULT_VALIDATION_MODE)
    )
    raw_window = (
        conservative_context_window
        if conservative_context_window is not None
        else config.get("conservative_context_window", DEFAULT_CONSERVATIVE_CONTEXT_WINDOW)
    )
    window = (
        raw_window
        if type(raw_window) is int and raw_window > 0
        else DEFAULT_CONSERVATIVE_CONTEXT_WINDOW
    )
    if executor:
        model, bundle = executor.bindings.model("compile"), executor.bindings.credentials()
    policy_record = capacity_policy(
        {**config, "model": model},
        custom_endpoint=bool(bundle and bundle.base_url),
        tokenizer_snapshot=captured.get("tokenizer_asset") if captured else None,
        base_url=bundle.base_url if bundle else None,
    )
    if policy_record["unknown_reason"]:
        if mode is ValidationMode.LENIENT:
            measure: TokenMeasure | None = conservative_compile_measure(
                model, context_window=window
            )
            _emit_capacity_fallback_warning(model, window, policy_record["unknown_reason"])
        else:
            measure = None
    else:
        measure = TokenMeasure(policy_record)
    executor = executor or CompletionExecutor(
        RoleBindings(
            model,
            bundle or LlmCredentialBundle(),
            generation=config.get("role_generation"),
        )
    )
    return CompileCapacity(executor, measure, policy=mode, conservative_context_window=window)
