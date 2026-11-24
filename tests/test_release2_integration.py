"""End-to-end Release 2.0.0 cross-layer integration tests.

Verifies the unified flow across:
- SQLite v41 DiagnosticsStore (diagnostics + deferred pages)
- FastAPI Sidecar runtime routes (/diagnostics, /retry-pages, /events SSE)
- Validation settings (/api/v1/settings/validation) & propagation into config/snapshot/connections
- Pluggable parser providers (/api/v1/parsers/providers, /api/v1/parsers/probe)
- Daemon script entry point registration in pyproject.toml
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ultrakb import config
from ultrakb.application.knowledge_bases import initialize_kb
from ultrakb.application.model_connections import ConnectionRequired, require_verified_connection
from ultrakb.config import register_kb_alias, resolve_effective_config
from ultrakb.config_snapshot import read_snapshot
from ultrakb.daemon import build_sidecar_app
from ultrakb.runtime.event_bus import RuntimeEventBus
from ultrakb.runtime.events import RUNTIME_EVENT_SCHEMA, RuntimeEventType
from ultrakb.runtime.tasks import TaskManager
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.database import open_database
from ultrakb.storage.diagnostics_store import DiagnosticsStore
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationSeverity,
)


def _setup_kb(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str = "rel2-kb") -> Path:
    global_dir = tmp_path / "global-cfg"
    monkeypatch.setattr(config, "GLOBAL_CONFIG_DIR", global_dir)
    monkeypatch.setattr(config, "GLOBAL_CONFIG_PATH", global_dir / "global.yaml")
    kb_dir = tmp_path / "kbs" / name
    initialize_kb(kb_dir, seed_environment=False)
    register_kb_alias(name, kb_dir)
    return kb_dir


@pytest.mark.integration
def test_release2_full_sidecar_diagnostics_retry_validation_parsers_and_sse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    kb_dir = _setup_kb(tmp_path, monkeypatch, "rel2-kb")
    token = "release2-integration-bearer-token-256bit"
    monkeypatch.setenv("ULTRAKB_API_TOKEN", token)
    headers = {"Authorization": f"Bearer {token}"}

    # 1. Admit a real source document and persist diagnostics + deferred pages via DiagnosticsStore
    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity

    doc_path = tmp_path / "attention-paper.md"
    doc_path.write_text(
        "# Attention Is All You Need\n\nTransformer architecture.",
        encoding="utf-8",
    )
    revision = CatalogStore(kb_dir, identity).admit(doc_path, source_key="attention-paper")
    source_id = revision.source_id

    diag_store = DiagnosticsStore(kb_dir, identity)
    diag_store.record_diagnostics(
        source_id,
        [
            DiagnosticItem(
                code="ghost_wikilinks_stripped",
                severity=ValidationSeverity.AUTO_REPAIRED,
                stage=PipelineStage.COMPILING_PAGES.value,
                message="自动剥离 2 个未定义双链，已保留原文字",
                target_path="concepts/transformer.md",
                repair_action="stripped_brackets",
                recoverable=False,
                suggested_action=SuggestedAction.NONE.value,
            ),
            DiagnosticItem(
                code="page_deferred",
                severity=ValidationSeverity.SOFT_WARNING,
                stage=PipelineStage.COMPILING_PAGES.value,
                message="单页 JSON 截断，已跳过并加入待补队列",
                target_path="concepts/kv-cache.md",
                repair_action="deferred_page",
                recoverable=True,
                suggested_action=SuggestedAction.RETRY_PAGE.value,
            ),
        ],
        source_revision_id=revision.revision_id,
    )
    diag_store.record_deferred_pages(
        source_id,
        ["concepts/kv-cache.md", "entities/vaswani.md"],
        reason_code="page_response_truncated",
        reason_message="单页输出截断，等待补跑",
    )

    bus = RuntimeEventBus()
    tm = TaskManager(history_dir=tmp_path / "task-history", event_bus=bus)
    submitted_requests: list[tuple[str, Any]] = []

    def _fake_start(self: TaskManager, task: Any) -> None:
        submitted_requests.append((task.view.id, task.requests))

    monkeypatch.setattr(TaskManager, "_start", _fake_start)
    app = build_sidecar_app(task_manager=tm, event_bus=bus, api_token=token)

    try:
        with TestClient(app) as client:
            # 2. GET /api/v1/runtime/sources/{id}/diagnostics returns DiagnosticsStore records
            diag_resp = client.get(
                f"/api/v1/runtime/sources/{source_id}/diagnostics",
                params={"kb": "rel2-kb"},
                headers=headers,
            )
            assert diag_resp.status_code == 200, diag_resp.text
            diag_body = diag_resp.json()
            assert diag_body["kb"] == "rel2-kb"
            assert diag_body["source_id"] == source_id
            assert diag_body["storage_available"] is True
            assert len(diag_body["diagnostics"]) == 2
            assert {d["code"] for d in diag_body["diagnostics"]} == {
                "ghost_wikilinks_stripped",
                "page_deferred",
            }
            assert len(diag_body["deferred_pages"]) == 2
            assert {p["page_path"] for p in diag_body["deferred_pages"]} == {
                "concepts/kv-cache.md",
                "entities/vaswani.md",
            }
            assert diag_body["counts"] == {
                "hard_error": 0,
                "auto_repaired": 1,
                "soft_warning": 1,
                "deferred_pending": 2,
            }

            # 3a. POST /retry-pages with omitted page_paths auto-loads pending deferred pages
            auto_retry = client.post(
                f"/api/v1/runtime/sources/{source_id}/retry-pages",
                headers=headers,
                json={"kb": "rel2-kb"},
            )
            assert auto_retry.status_code == 200, auto_retry.text
            auto_body = auto_retry.json()
            assert auto_body["mode"] == "refresh_pages"
            assert auto_body["deferred_matched"] == 2
            assert set(auto_body["page_paths"]) == {
                "concepts/kv-cache.md",
                "entities/vaswani.md",
            }
            assert auto_body["task"]["id"] == auto_body["task_id"]

            # 3b. POST /retry-pages with explicit single page_path targets only that page
            single_retry = client.post(
                f"/api/v1/runtime/sources/{source_id}/retry-pages",
                headers=headers,
                json={"kb": "rel2-kb", "page_paths": ["concepts/kv-cache.md"]},
            )
            assert single_retry.status_code == 200, single_retry.text
            assert single_retry.json()["mode"] == "refresh_pages"
            assert single_retry.json()["page_paths"] == ["concepts/kv-cache.md"]

            # 3c. POST /retry-pages with full_source=True submits RetrySource
            full_retry = client.post(
                f"/api/v1/runtime/sources/{source_id}/retry-pages",
                headers=headers,
                json={"kb": "rel2-kb", "full_source": True},
            )
            assert full_retry.status_code == 200, full_retry.text
            assert full_retry.json()["mode"] == "retry_source"
            assert full_retry.json()["page_paths"] == []

            # 4. GET/PUT /api/v1/settings/validation & propagation into snapshot/connections
            v_default = client.get(
                "/api/v1/settings/validation",
                params={"kb": "rel2-kb"},
                headers=headers,
            )
            assert v_default.status_code == 200, v_default.text
            assert v_default.json()["mode"] == "lenient"
            assert v_default.json()["policy"]["allow_partial_publish"] is True

            # Configure dummy API key so connection is 'unverified' (not 'missing')
            monkeypatch.setenv("OPENAI_API_KEY", "sk-test-dummy-key")
            snap_lenient = read_snapshot(kb_dir)
            assert snap_lenient.values()["effective"]["validation_mode"] == "lenient"
            soft_diag = require_verified_connection(snap_lenient)
            assert soft_diag is not None
            assert soft_diag.code == "connection_unverified"
            assert soft_diag.severity is ValidationSeverity.SOFT_WARNING

            # Switch KB to strict via REST API and verify propagation
            v_strict = client.put(
                "/api/v1/settings/validation",
                headers=headers,
                json={
                    "kb": "rel2-kb",
                    "mode": "strict",
                    "allow_partial_publish": False,
                    "enable_llm_link_disambiguation": True,
                },
            )
            assert v_strict.status_code == 200, v_strict.text
            assert v_strict.json()["mode"] == "strict"
            assert v_strict.json()["source"] == "kb"
            assert v_strict.json()["policy"]["allow_partial_publish"] is False
            assert v_strict.json()["policy"]["enable_llm_link_disambiguation"] is True

            effective_strict, _ = resolve_effective_config(kb_dir)
            assert effective_strict["validation_mode"] == "strict"
            snap_strict = read_snapshot(kb_dir)
            assert snap_strict.values()["effective"]["validation_mode"] == "strict"
            with pytest.raises(ConnectionRequired):
                require_verified_connection(snap_strict)

            # 5. GET /api/v1/parsers/providers + PUT + POST /api/v1/parsers/probe
            p_list = client.get(
                "/api/v1/parsers/providers",
                params={"kb": "rel2-kb"},
                headers=headers,
            )
            assert p_list.status_code == 200, p_list.text
            p_data = p_list.json()
            assert p_data["active_provider"] == "builtin_light"
            by_id = {p["provider_id"]: p for p in p_data["providers"]}
            assert by_id["builtin_light"]["available"] is True
            assert by_id["builtin_light"]["health"] == "available"
            assert "config" in by_id["builtin_light"]

            p_probe = client.post(
                "/api/v1/parsers/probe",
                headers=headers,
                json={"provider_id": "builtin_light", "kb": "rel2-kb"},
            )
            assert p_probe.status_code == 200, p_probe.text
            assert p_probe.json()["available"] is True

            # 6. SSE push & Last-Event-ID replay (ultrakb.runtime.event.v1)
            ev_diag = bus.publish_diagnostic(
                DiagnosticItem(
                    code="ghost_wikilinks_stripped",
                    severity=ValidationSeverity.AUTO_REPAIRED,
                    stage=PipelineStage.COMPILING_PAGES.value,
                    message="自动剥离未定义双链",
                    target_path="concepts/transformer.md",
                    repair_action="stripped_brackets",
                    recoverable=False,
                    suggested_action=SuggestedAction.NONE.value,
                ),
                kb_id="rel2-kb",
                task_id=auto_body["task_id"],
                source_id=source_id,
            )
            ev_done = bus.publish(
                RuntimeEventType.UNIT_FINISHED,
                kb_id="rel2-kb",
                task_id=auto_body["task_id"],
                source_id=source_id,
                status="PARTIAL_PUBLISHED",
                message="部分页面已发布，2 页待补跑",
            )

            sse = client.get(
                "/api/v1/runtime/events",
                params={"kb_id": "rel2-kb", "max_events": 1, "timeout_seconds": 1.0},
                headers={**headers, "Last-Event-ID": str(ev_diag.seq)},
            )
            assert sse.status_code == 200, sse.text
            assert f"id: {ev_done.seq}" in sse.text
            assert "event: unit.finished" in sse.text
            data_lines = [
                line.removeprefix("data:").strip()
                for line in sse.text.splitlines()
                if line.startswith("data:")
            ]
            assert len(data_lines) == 1
            wire = json.loads(data_lines[0])
            assert wire["schema"] == RUNTIME_EVENT_SCHEMA
            assert wire["seq"] == ev_done.seq
            assert wire["type"] == "unit.finished"
            assert wire["source_id"] == source_id
            assert wire["status"] == "PARTIAL_PUBLISHED"
    finally:
        tm.shutdown(stop=True)
        tm.join(timeout=5.0)


@pytest.mark.unit
def test_pyproject_registers_ultrakb_daemon_entrypoint():
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    scripts = data["project"]["scripts"]
    assert scripts.get("ultrakb-daemon") == "ultrakb.daemon:main"

    from ultrakb.daemon import main

    assert callable(main)
