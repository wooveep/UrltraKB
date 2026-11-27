"""Stage 0 frozen contract tests for validation policy, parsing, and runtime events."""

from __future__ import annotations

import ast
import json
from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from ultrakb.parsing import (
    DocumentParser,
    ExtractedAsset,
    LayoutMode,
    ParsedDocument,
    ParsedPage,
    ParseOptions,
    ParserCapabilities,
    ParserConfig,
    ParserProviderStatus,
    ProviderHealth,
)
from ultrakb.runtime.events import (
    RUNTIME_EVENT_SCHEMA,
    EventDiagnostic,
    EventProgress,
    EventUsage,
    RuntimeEvent,
    RuntimeEventType,
)
from ultrakb.validation_policy import (
    DEFAULT_ALLOW_PARTIAL_PUBLISH,
    DEFAULT_CONSERVATIVE_CONTEXT_WINDOW,
    DEFAULT_ENABLE_LLM_LINK_DISAMBIGUATION,
    DEFAULT_FALLBACK_ENCODINGS,
    DEFAULT_INPUT_CHANGED_RETRIES,
    DEFAULT_VALIDATION_MODE,
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationMode,
    ValidationPolicy,
    ValidationSeverity,
    parse_validation_mode,
)

pytestmark = pytest.mark.unit


class TestValidationPolicyContracts:
    def test_defaults_and_mode_parsing(self) -> None:
        assert DEFAULT_VALIDATION_MODE is ValidationMode.LENIENT
        assert DEFAULT_ALLOW_PARTIAL_PUBLISH is True
        assert DEFAULT_ENABLE_LLM_LINK_DISAMBIGUATION is False
        assert DEFAULT_CONSERVATIVE_CONTEXT_WINDOW == 65_536
        assert DEFAULT_INPUT_CHANGED_RETRIES == 3
        assert DEFAULT_FALLBACK_ENCODINGS == ("utf-8", "gb18030")

        assert parse_validation_mode(None) is ValidationMode.LENIENT
        assert parse_validation_mode(None, default=ValidationMode.STRICT) is ValidationMode.STRICT
        assert parse_validation_mode(" LENIENT ") is ValidationMode.LENIENT
        assert parse_validation_mode("strict") is ValidationMode.STRICT
        assert parse_validation_mode(ValidationMode.STRICT) is ValidationMode.STRICT

        with pytest.raises(ValueError, match="invalid validation mode"):
            parse_validation_mode("relaxed")
        with pytest.raises(ValueError, match="must be a string"):
            parse_validation_mode(123)  # type: ignore[arg-type]

    def test_validation_policy_presets_and_bounds(self) -> None:
        lenient = ValidationPolicy.for_mode("lenient")
        assert lenient.mode is ValidationMode.LENIENT
        assert not lenient.is_strict
        assert lenient.allow_partial_publish is True
        assert lenient.enable_llm_link_disambiguation is False
        assert lenient.input_changed_retries == 3
        assert lenient.to_dict()["mode"] == "lenient"

        strict = ValidationPolicy.for_mode("strict")
        assert strict.mode is ValidationMode.STRICT
        assert strict.is_strict
        assert strict.allow_partial_publish is False
        assert strict.enable_llm_link_disambiguation is True
        assert strict.input_changed_retries == 0

        with pytest.raises(ValueError, match="positive integer"):
            ValidationPolicy(conservative_context_window=0)
        with pytest.raises(ValueError, match="positive integer"):
            ValidationPolicy(conservative_context_window=True)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="non-negative integer"):
            ValidationPolicy(input_changed_retries=-1)

    def test_diagnostic_item_serialization_roundtrip(self) -> None:
        item = DiagnosticItem(
            code="ghost_wikilinks_stripped",
            severity=ValidationSeverity.AUTO_REPAIRED,
            stage=PipelineStage.COMPILING_PAGES.value,
            message="自动剥离 3 个未定义双链，已保留原文字",
            target_path="wiki/concepts/foo.md",
            repair_action="stripped_brackets",
            recoverable=False,
            suggested_action=SuggestedAction.NONE.value,
        )
        raw = item.to_dict()
        assert raw == {
            "code": "ghost_wikilinks_stripped",
            "severity": "auto_repaired",
            "stage": "compiling_pages",
            "message": "自动剥离 3 个未定义双链，已保留原文字",
            "target_path": "wiki/concepts/foo.md",
            "repair_action": "stripped_brackets",
            "recoverable": False,
            "suggested_action": "none",
        }
        restored = DiagnosticItem.from_dict(raw)
        assert restored == item

        with pytest.raises(FrozenInstanceError):
            item.code = "other"  # type: ignore[misc]

    def test_diagnostic_item_from_dict_validation_boundaries(self) -> None:
        minimal = DiagnosticItem.from_dict(
            {
                "code": "page_deferred",
                "severity": "soft_warning",
                "stage": "compiling_pages",
                "message": "衍生页生成超时，已加入待补队列",
            }
        )
        assert minimal.recoverable is False
        assert minimal.suggested_action == "none"
        assert minimal.target_path is None

        with pytest.raises(TypeError, match="mapping"):
            DiagnosticItem.from_dict(["not", "a", "dict"])  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="missing required"):
            DiagnosticItem.from_dict({"code": "x"})
        with pytest.raises(ValueError, match="unexpected DiagnosticItem fields"):
            DiagnosticItem.from_dict(
                {
                    "code": "x",
                    "severity": "soft_warning",
                    "stage": "parsing",
                    "message": "ok",
                    "extra": 1,
                }
            )
        with pytest.raises(ValueError, match="invalid severity"):
            DiagnosticItem.from_dict(
                {
                    "code": "x",
                    "severity": "fatal",
                    "stage": "parsing",
                    "message": "ok",
                }
            )
        with pytest.raises(ValueError, match="invalid stage"):
            DiagnosticItem.from_dict(
                {
                    "code": "x",
                    "severity": "hard_error",
                    "stage": "unknown_stage",
                    "message": "ok",
                }
            )
        with pytest.raises(ValueError, match="invalid suggested_action"):
            DiagnosticItem.from_dict(
                {
                    "code": "x",
                    "severity": "soft_warning",
                    "stage": "parsing",
                    "message": "ok",
                    "suggested_action": "reboot",
                }
            )
        with pytest.raises(TypeError, match="recoverable must be a bool"):
            DiagnosticItem.from_dict(
                {
                    "code": "x",
                    "severity": "soft_warning",
                    "stage": "parsing",
                    "message": "ok",
                    "recoverable": 1,
                }
            )
        with pytest.raises(ValueError, match="target_path"):
            DiagnosticItem(
                code="x",
                severity=ValidationSeverity.SOFT_WARNING,
                stage="parsing",
                message="ok",
                target_path="   ",
            )


class TestParsingContracts:
    def test_capabilities_normalization_and_matching(self) -> None:
        caps = ParserCapabilities(
            provider_id="builtin_pymupdf",
            extensions=("PDF", ".pdf", " .xps "),
            supports_layout_pdf=True,
            supports_ocr=False,
            requires_network=False,
            display_name="Built-in PyMuPDF",
            priority=10,
        )
        assert caps.extensions == (".pdf", ".xps")
        assert caps.supports_extension(".PDF")
        assert caps.supports_extension("pdf")
        assert not caps.supports_extension(".docx")
        assert not caps.supports_extension("")
        assert caps.to_dict()["extensions"] == [".pdf", ".xps"]

        with pytest.raises(ValueError, match="at least one"):
            ParserCapabilities(
                provider_id="empty",
                extensions=(),
                supports_layout_pdf=False,
                supports_ocr=False,
                requires_network=False,
            )
        with pytest.raises(ValueError, match="invalid file extension"):
            ParserCapabilities(
                provider_id="bad",
                extensions=(".",),
                supports_layout_pdf=False,
                supports_ocr=False,
                requires_network=False,
            )

    def test_parse_options_pages_assets_and_document_contract(self, tmp_path: Path) -> None:
        opts = ParseOptions(
            validation_mode=ValidationMode.LENIENT,
            enable_ocr=True,
            page_range=(1, 5),
            max_pages=50,
            timeout_seconds=30.0,
            asset_output_dir=tmp_path,
        )
        assert opts.validation_mode is ValidationMode.LENIENT

        with pytest.raises(ValueError, match="start must be <= end"):
            ParseOptions(page_range=(5, 2))
        with pytest.raises(ValueError, match="positive integer"):
            ParseOptions(page_range=(0, 2))
        with pytest.raises(ValueError, match="positive integer"):
            ParseOptions(max_pages=0)
        with pytest.raises(ValueError, match="positive number"):
            ParseOptions(timeout_seconds=0)

        page = ParsedPage(
            page_number=1,
            markdown="# Title\n\nBody",
            text="Title Body",
            width=595.0,
            height=842.0,
            ocr_applied=False,
            has_images=True,
            asset_ids=("fig-1",),
        )
        asset = ExtractedAsset(
            asset_id="fig-1",
            media_type="image/png",
            filename="fig-1.png",
            page_number=1,
            sha256="deadbeef",
            storage_path=tmp_path / "fig-1.png",
            data=b"\x89PNG",
            width=640,
            height=480,
            caption="Figure 1",
        )
        diag = DiagnosticItem(
            code="parser_fallback_markitdown",
            severity=ValidationSeverity.AUTO_REPAIRED,
            stage="parsing",
            message="已自动降级为内置轻量解析器",
            repair_action="fallback_to_builtin",
        )
        doc = ParsedDocument(
            markdown="# Title\n\nBody",
            pages=(page,),
            assets=(asset,),
            layout_mode="fixed_layout",
            provider_id="builtin_pymupdf",
            diagnostics=(diag,),
            metadata={"page_count": 1},
        )
        assert doc.layout_mode is LayoutMode.FIXED_LAYOUT
        dumped = doc.to_dict()
        assert dumped["layout_mode"] == "fixed_layout"
        assert dumped["pages"][0]["page_number"] == 1
        assert "data" not in dumped["assets"][0]
        assert dumped["assets"][0]["storage_path"] == (tmp_path / "fig-1.png").as_posix()
        assert dumped["diagnostics"][0]["code"] == "parser_fallback_markitdown"

        with pytest.raises(ValueError, match="invalid layout_mode"):
            ParsedDocument(
                markdown="",
                pages=(),
                assets=(),
                layout_mode="unknown_mode",
                provider_id="builtin_pymupdf",
            )

    def test_provider_status_and_protocol_conformance(self, tmp_path: Path) -> None:
        caps = ParserCapabilities(
            provider_id="test_parser",
            extensions=(".pdf",),
            supports_layout_pdf=True,
            supports_ocr=True,
            requires_network=True,
        )
        status = ParserProviderStatus(
            provider_id=caps.provider_id,
            capabilities=caps,
            available=False,
            health=ProviderHealth.UNAVAILABLE,
            reason="API endpoint not configured",
            latency_ms=12.5,
        )
        assert status.to_dict()["health"] == "unavailable"

        with pytest.raises(ValueError, match="must match capabilities.provider_id"):
            ParserProviderStatus(
                provider_id="other_provider",
                capabilities=caps,
                available=True,
            )
        with pytest.raises(ValueError, match="non-negative"):
            ParserProviderStatus(
                provider_id=caps.provider_id,
                capabilities=caps,
                available=True,
                latency_ms=-1.0,
            )

        class _DummyParser:
            capabilities = caps

            def is_available(self, config: ParserConfig) -> tuple[bool, str | None]:
                return (config.enabled, None if config.enabled else "disabled")

            def parse(self, source_path: Path, *, options: ParseOptions) -> ParsedDocument:
                return ParsedDocument(
                    markdown=source_path.name,
                    pages=(),
                    assets=(),
                    layout_mode=LayoutMode.STRUCTURED_MARKDOWN,
                    provider_id=self.capabilities.provider_id,
                )

        parser = _DummyParser()
        assert isinstance(parser, DocumentParser)
        ok, reason = parser.is_available(ParserConfig(provider_id=caps.provider_id))
        assert (ok, reason) == (True, None)
        parsed = parser.parse(tmp_path / "demo.pdf", options=ParseOptions())
        assert parsed.markdown == "demo.pdf"


class TestRuntimeEventContracts:
    def test_all_twelve_event_types_are_frozen(self) -> None:
        expected = {
            "task.updated",
            "unit.stage",
            "unit.page_completed",
            "unit.diagnostic",
            "unit.heartbeat",
            "unit.finished",
            "chat.delta",
            "chat.tool_call",
            "chat.tool_done",
            "chat.final",
            "watch.updated",
            "log.entry",
        }
        assert {e.value for e in RuntimeEventType} == expected

    def test_wire_roundtrip_and_sse_encoding(self) -> None:
        raw_payload = {
            "schema": "ultrakb.runtime.event.v1",
            "seq": 1042,
            "ts": "2026-11-24T10:00:00Z",
            "type": "unit.diagnostic",
            "kb_id": "kb_001",
            "task_id": "task_001",
            "source_id": "src_001",
            "stage": "compiling_pages",
            "progress": {"current": 4, "total": 10, "unit": "pages", "percent": 40},
            "diagnostic": {
                "code": "ghost_wikilinks_stripped",
                "severity": "auto_repaired",
                "message": "自动剥离 3 个未定义双链，已保留原文字",
                "target_path": "wiki/concepts/foo.md",
                "repair_action": "stripped_brackets",
                "recoverable": False,
                "suggested_action": "none",
            },
            "usage": {"prompt_tokens": 12400, "completion_tokens": 1850, "calls": 6},
        }
        event = RuntimeEvent.model_validate(raw_payload)
        assert event.schema_version == RUNTIME_EVENT_SCHEMA
        assert event.seq == 1042
        assert event.type is RuntimeEventType.UNIT_DIAGNOSTIC
        assert event.stage is PipelineStage.COMPILING_PAGES
        assert event.diagnostic is not None
        assert event.diagnostic.severity is ValidationSeverity.AUTO_REPAIRED

        wire = event.to_wire_dict()
        assert wire["schema"] == "ultrakb.runtime.event.v1"
        assert wire["ts"] == "2026-11-24T10:00:00Z"
        assert wire["usage"] == {"prompt_tokens": 12400, "completion_tokens": 1850, "calls": 6}

        sse = event.to_sse_payload()
        assert sse.endswith("\n\n")
        lines = sse.strip("\n").split("\n")
        assert lines[0] == "id: 1042"
        assert lines[1] == "event: unit.diagnostic"
        assert lines[2].startswith("data: ")
        json_str = lines[2].removeprefix("data: ")
        assert "自动剥离 3 个未定义双链" in json_str
        assert json.loads(json_str) == wire
        reparsed = RuntimeEvent.model_validate_json(json_str)
        assert reparsed == event

    def test_diagnostic_bridge_and_timezone_normalization(self) -> None:
        item = DiagnosticItem(
            code="page_deferred",
            severity=ValidationSeverity.SOFT_WARNING,
            stage="compiling_pages",
            message="概念页写入延迟",
            target_path="wiki/concepts/bar.md",
            recoverable=True,
            suggested_action="retry_page",
        )
        ev_diag = EventDiagnostic.from_diagnostic_item(item)
        assert ev_diag.to_diagnostic_item() == item

        ev_diag_no_stage = EventDiagnostic(
            code="page_deferred",
            severity=ValidationSeverity.SOFT_WARNING,
            message="概念页写入延迟",
        )
        with pytest.raises(ValueError, match="stage is required"):
            ev_diag_no_stage.to_diagnostic_item()
        converted = ev_diag_no_stage.to_diagnostic_item(
            fallback_stage=PipelineStage.COMPILING_PAGES
        )
        assert converted.stage == "compiling_pages"

        tz_plus_8 = timezone(timedelta(hours=8))
        ev = RuntimeEvent(
            seq=1,
            ts=datetime(2026, 11, 24, 18, 0, 0, tzinfo=tz_plus_8),
            type=RuntimeEventType.CHAT_TOOL_DONE,
            session_id="sess_1",
            payload={"tool": "search_wiki", "ok": True},
        )
        assert ev.to_wire_dict()["ts"] == "2026-11-24T10:00:00Z"

    def test_pydantic_strict_validation_and_invariants(self) -> None:
        base = {
            "schema": "ultrakb.runtime.event.v1",
            "seq": 1,
            "ts": "2026-11-24T10:00:00Z",
            "type": "task.updated",
        }
        ev = RuntimeEvent.model_validate(base)
        with pytest.raises(ValidationError):
            ev.seq = 2  # type: ignore[misc]

        with pytest.raises(ValidationError):
            RuntimeEvent.model_validate({**base, "unknown_field": 123})
        with pytest.raises(ValidationError):
            RuntimeEvent.model_validate({**base, "schema": "ultrakb.runtime.event.v2"})
        with pytest.raises(ValidationError):
            RuntimeEvent.model_validate({**base, "seq": 0})
        with pytest.raises(ValidationError):
            RuntimeEvent.model_validate({**base, "seq": "1"})
        with pytest.raises(ValidationError):
            RuntimeEvent.model_validate({**base, "seq": True})
        with pytest.raises(ValidationError):
            RuntimeEvent.model_validate({**base, "ts": "2026-11-24T10:00:00"})
        with pytest.raises(ValidationError):
            RuntimeEvent.model_validate({**base, "type": "task.unknown"})
        with pytest.raises(ValidationError):
            RuntimeEvent.model_validate({**base, "type": "unit.diagnostic"})
        with pytest.raises(ValidationError):
            RuntimeEvent.model_validate({**base, "type": "unit.stage"})

        with pytest.raises(ValidationError):
            EventProgress(current=5, total=3)
        with pytest.raises(ValidationError):
            EventProgress.model_validate({"current": "1", "total": 5})
        with pytest.raises(ValidationError):
            EventProgress(current=1, total=5, percent=101.0)
        with pytest.raises(ValidationError):
            EventUsage.model_validate({"prompt_tokens": -1, "completion_tokens": 0, "calls": 0})
        with pytest.raises(ValidationError):
            EventUsage.model_validate({"prompt_tokens": True, "completion_tokens": 0, "calls": 0})
        with pytest.raises(ValidationError):
            EventDiagnostic.model_validate(
                {
                    "code": "x",
                    "severity": "soft_warning",
                    "message": "ok",
                    "recoverable": "false",
                }
            )
        with pytest.raises(ValidationError):
            EventDiagnostic(
                code="   ",
                severity=ValidationSeverity.HARD_ERROR,
                message="ok",
            )


def test_stage0_contract_modules_size_and_dependency_hygiene() -> None:
    root = Path(__file__).resolve().parent.parent
    contract_paths = [
        root / "ultrakb/validation_policy.py",
        root / "ultrakb/parsing/__init__.py",
        root / "ultrakb/parsing/contracts.py",
        root / "ultrakb/runtime/events.py",
    ]
    forbidden_leaves = {"cli", "api", "desktop", "daemon", "terminal_answers"}
    for path in contract_paths:
        lines = path.read_bytes().splitlines()
        assert len(lines) < 300, f"{path.name} exceeded 300-line Stage 0 budget ({len(lines)})"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            modules: list[str] = []
            if isinstance(node, ast.Import):
                modules = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            for mod in modules:
                if mod.startswith("ultrakb."):
                    leaf = mod.removeprefix("ultrakb.").split(".")[0]
                    assert leaf not in forbidden_leaves and not leaf.startswith(("cli_", "api_")), (
                        f"{path.name} must not depend on entrypoint module {mod}"
                    )
