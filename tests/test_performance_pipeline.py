"""Tests for P1+P2+P3 long-document performance pipeline and concurrency controls."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

from ultrakb.adaptive_concurrency import AdaptiveConcurrencyGate, is_rate_limit_error
from ultrakb.application.settings import (
    apply_global_config_patch,
    apply_kb_config_patch,
    read_global_config,
    read_kb_config,
)
from ultrakb.application.settings_data import GlobalConfigPatchRequest, KbConfigPatchRequest
from ultrakb.config import LlmCredentialBundle
from ultrakb.index_llm import PageIndexLLM
from ultrakb.llm_bindings import RoleBindings
from ultrakb.llm_execution import CompletionExecutor, ModelCallPolicy
from ultrakb.pdf_outline import extract_verified_pdf_outline


def _make_pdf_with_toc(
    pages: list[str],
    toc: list[list[object]],
) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_text((72, 72), text)
    if toc:
        doc.set_toc(toc)
    data = doc.tobytes()
    doc.close()
    return data


def test_adaptive_concurrency_gate_aimd_backoff_and_recovery():
    gate = AdaptiveConcurrencyGate(max_concurrency=6, min_concurrency=1, recovery_threshold=3)
    assert gate.current_limit == 6

    # Rate limit halves concurrency: 6 -> 3 -> 1
    gate.on_rate_limit()
    assert gate.current_limit == 3
    gate.on_rate_limit()
    assert gate.current_limit == 1
    gate.on_rate_limit()
    assert gate.current_limit == 1

    # Additive recovery after recovery_threshold successes
    gate.on_success()
    gate.on_success()
    assert gate.current_limit == 1
    gate.on_success()
    assert gate.current_limit == 2

    # Active slots obey current_limit
    assert gate.acquire(blocking=False) is True
    assert gate.acquire(blocking=False) is True
    assert gate.acquire(blocking=False) is False
    gate.release()
    gate.release()


def test_adaptive_concurrency_gate_cooldown_and_rate_limit_detection():
    gate = AdaptiveConcurrencyGate(max_concurrency=4, recovery_threshold=2)
    gate.on_rate_limit(retry_after=0.05)
    assert gate.current_limit == 2
    assert gate.acquire(blocking=False) is False
    assert gate.acquire(blocking=True, timeout=0.5) is True
    gate.release()

    class _Fake429(Exception):
        status_code = 429
        response = SimpleNamespace(headers={"Retry-After": "2.5"})

    detected, retry_after = is_rate_limit_error(_Fake429("too many requests"))
    assert detected is True
    assert retry_after == 2.5

    detected_other, _ = is_rate_limit_error(ValueError("unrelated"))
    assert detected_other is False


def test_extract_verified_pdf_outline_accepts_valid_and_subdivides_large_leaves():
    pages = [f"Page {i} cover" for i in range(1, 31)]
    pages[2] = "Chapter 1 Architecture Overview\nDetails about architecture."
    pages[10] = "1.1 Storage Engine\nStorage details."
    pages[15] = "Chapter 2 Deployment Guide\nDeployment steps."
    toc = [
        [1, "Chapter 1 Architecture Overview", 3],
        [2, "1.1 Storage Engine", 11],
        [1, "Chapter 2 Deployment Guide", 16],
    ]
    raw = _make_pdf_with_toc(pages, toc)
    tree = extract_verified_pdf_outline(raw, pages, max_pages_per_leaf=10)
    assert tree is not None
    # Front matter prepended for pages 1-2
    assert tree[0]["title"] == "Front Matter"
    assert tree[0]["start_index"] == 1
    assert tree[0]["end_index"] == 2
    assert tree[1]["title"] == "Chapter 1 Architecture Overview"
    assert tree[1]["nodes"][0]["title"] == "1.1 Storage Engine"
    # Chapter 2 spans pages 16..30 (15 pages > max_pages_per_leaf=10) -> subdivided
    chap2 = tree[2]
    assert chap2["title"] == "Chapter 2 Deployment Guide"
    assert chap2["start_index"] == 16
    assert chap2["end_index"] == 30
    assert len(chap2["nodes"]) == 2
    assert chap2["nodes"][0]["end_index"] == 25
    assert chap2["nodes"][1]["start_index"] == 26
    assert chap2["nodes"][1]["end_index"] == 30


def test_extract_verified_pdf_outline_rejects_corrupt_or_mismatched_bookmarks():
    pages = [f"Completely unrelated body text on page {i}" for i in range(1, 21)]
    # Mismatched bookmark titles should fail text verification
    bad_titles = [
        [1, "Quantum Mechanics", 1],
        [1, "Relativity Theory", 7],
        [1, "String Theory", 15],
    ]
    assert extract_verified_pdf_outline(_make_pdf_with_toc(pages, bad_titles), pages) is None

    # Non-monotonic bookmarks should fail monotonicity guardrail
    pages_matched = [f"Section {i} heading" for i in range(1, 21)]
    non_monotonic = [
        [1, "Section 15", 15],
        [1, "Section 3", 3],
        [1, "Section 18", 18],
        [1, "Section 2", 2],
    ]
    non_mono_pdf = _make_pdf_with_toc(pages_matched, non_monotonic)
    assert extract_verified_pdf_outline(non_mono_pdf, pages_matched) is None

    # Low-coverage bookmarks (only first 3 pages of a 20-page doc) should reject
    low_cov = [
        [1, "Section 1", 1],
        [1, "Section 2", 2],
        [1, "Section 3", 3],
    ]
    assert (
        extract_verified_pdf_outline(_make_pdf_with_toc(pages_matched, low_cov), pages_matched)
        is None
    )


def test_extract_verified_pdf_outline_prefers_body_heading_over_stale_bookmark():
    pages = [f"Body content page {i}" for i in range(1, 21)]
    pages[0] = "1.1 系统架构总览\n正文详细描述。"
    pages[6] = "1.2 存储引擎高可用设计\n正文详细描述存储引擎。"
    pages[12] = "2.1 集群部署与运维\n正文详细描述部署。"  # actual heading is on page 13 (idx 12)
    pages[17] = "2.2 故障排查指南\n正文排查步骤。"

    toc = [
        [1, "1.1 系统架构总览", 1],
        # Stale bookmark title with same section number -> body heading must win
        [1, "1.2 旧版过时书签标题", 7],
        # Off-by-one page drift (bookmark says 12, actual heading is on 13) -> snap to 13
        [1, "2.1 集群部署与运维", 12],
        # Phantom bookmark absent from body -> dropped without corrupting tree
        [2, "完全不存在的幽灵章节", 15],
        [1, "2.2 故障排查指南", 18],
    ]
    tree = extract_verified_pdf_outline(_make_pdf_with_toc(pages, toc), pages)
    assert tree is not None
    titles = [node["title"] for node in tree]
    assert titles == [
        "1.1 系统架构总览",
        "1.2 存储引擎高可用设计",
        "2.1 集群部署与运维",
        "2.2 故障排查指南",
    ]
    assert tree[1]["title_origin"] == "body_reconciled"
    assert tree[1]["title_correction"]["from"] == "1.2 旧版过时书签标题"
    assert tree[2]["start_index"] == 13
    assert tree[-1]["end_index"] == 20


def test_outline_rejects_reversed_body_coordinates_after_bookmark_correction():
    pages = [
        "1 System overview\nOverview text.",
        "3 Data retention\nRetention text.",
        "An unrelated page between sections.",
        "2 Storage layout\nLayout text.",
        "More unrelated content.",
        "4 Deployment guide\nDeployment text.",
    ]
    toc = [
        [1, "1 System overview", 1],
        [1, "2 Storage layout", 3],
        [1, "3 Data retention", 3],
        [1, "4 Deployment guide", 6],
    ]
    assert extract_verified_pdf_outline(_make_pdf_with_toc(pages, toc), pages) is None


@pytest.mark.asyncio
async def test_run_node_batches_executes_batches_concurrently_and_preserves_order():
    from pageindex.config import max_concurrency_scope
    from pageindex.index.node_batches import node_batch_scope, node_work, run_node_batches
    from pageindex.llm import IndexResponse, llm_client_scope

    active = 0
    peak = 0

    class _FakeIndexClient:
        def complete(self, messages, *, stage):
            raise NotImplementedError

        async def acomplete(self, messages, *, stage):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            try:
                await asyncio.sleep(0.03)
                payload = json.loads(messages[0]["content"].split("Node work:\n", 1)[1])
                results = [
                    {"id": node["id"], "summary": f"Summary for {node['title']}"}
                    for node in payload["nodes"]
                ]
                return IndexResponse(json.dumps({"results": results}), "finished")
            finally:
                active -= 1

    works = [
        node_work(
            "summary",
            {"title": f"Section {i}", "start_index": i},
            [{"id": f"c-{i}", "text": f"Text {i}"}],
            "test-model",
            source="test",
            position=i,
        )
        for i in range(1, 10)
    ]

    with (
        llm_client_scope(_FakeIndexClient()),
        max_concurrency_scope(3),
        node_batch_scope(3),
    ):
        output = await run_node_batches(works, "summary", "test-model")

    assert peak >= 2
    expected_summaries = [f"Summary for Section {i}" for i in range(1, 10)]
    assert [item["summary"] for item in output] == expected_summaries


def test_find_toc_pages_scans_concurrently_and_preserves_contiguous_range():
    from pageindex.config import max_concurrency_scope
    from pageindex.index.page_index import find_toc_pages
    from pageindex.llm import IndexResponse, llm_client_scope

    lock = threading.Lock()
    active = 0
    peak = 0

    class _FakeTocClient:
        async def acomplete(self, messages, *, stage):
            return self.complete(messages, stage=stage)

        def complete(self, messages, *, stage):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            try:
                time.sleep(0.03)
                text = messages[0]["content"]
                is_toc = "TOC_MARKER" in text
                return IndexResponse(
                    json.dumps({"thinking": "ok", "toc_detected": "yes" if is_toc else "no"}),
                    "finished",
                )
            finally:
                with lock:
                    active -= 1

    pages = [
        ("Cover page", 10),
        ("TOC_MARKER page 1", 10),
        ("TOC_MARKER page 2", 10),
        ("Chapter 1 body", 10),
        ("Chapter 2 body", 10),
        ("TOC_MARKER late false positive", 10),
    ]
    opt = SimpleNamespace(toc_check_page_num=6, model="test-model")
    with llm_client_scope(_FakeTocClient()), max_concurrency_scope(4):
        found = find_toc_pages(0, pages, opt)

    assert peak >= 2
    assert found == [1, 2]


def test_role_bindings_index_model_and_pageindex_reasoning_effort():
    bundle = LlmCredentialBundle(api_key="test-key", base_url="https://api.example.com/v1")
    bindings = RoleBindings(
        "openai/main-model",
        bundle,
        index_model="openai/fast-index-model",
    )
    assert bindings.model("compile") == "openai/main-model"
    assert bindings.model("document_index") == "openai/fast-index-model"

    executor = CompletionExecutor(bindings, ModelCallPolicy(concurrency=4))
    llm_low = PageIndexLLM(executor, default_reasoning_effort="low")
    prepared = executor.prepare_request(
        "document_index",
        llm_low._request([{"role": "user", "content": "hi"}], "structure"),
    )
    assert prepared["model"] == "openai/fast-index-model"
    assert prepared["reasoning_effort"] == "low"
    assert prepared["allowed_openai_params"] == ["reasoning_effort"]

    # Explicit role_generation takes precedence over default_reasoning_effort
    explicit_bindings = RoleBindings(
        "openai/main-model",
        bundle,
        generation={"document_index": {"reasoning_effort": "none"}},
    )
    explicit_exec = CompletionExecutor(explicit_bindings, ModelCallPolicy(concurrency=4))
    llm_with_default = PageIndexLLM(explicit_exec, default_reasoning_effort="low")
    prepared_explicit = explicit_exec.prepare_request(
        "document_index",
        llm_with_default._request([{"role": "user", "content": "hi"}], "structure"),
    )
    assert prepared_explicit["reasoning_effort"] == "none"


def test_performance_settings_global_and_kb_patch_roundtrip(tmp_path: Path, monkeypatch):
    from ultrakb import config
    from ultrakb.application.knowledge_bases import initialize_kb

    gdir = tmp_path / "global_cfg"
    monkeypatch.setattr(config, "GLOBAL_CONFIG_DIR", gdir)
    monkeypatch.setattr(config, "GLOBAL_CONFIG_PATH", gdir / "global.yaml")
    monkeypatch.setattr(config, "GLOBAL_CONFIG_LOCK_PATH", gdir / "global.lock")

    apply_global_config_patch(
        GlobalConfigPatchRequest(
            config={
                "index_model": "openai/qwen-flash",
                "index_reasoning_effort": "low",
                "compile_profile": "fast",
                "compile_concurrency": 10,
                "document_summary_concurrency": 6,
                "model_policy": {"concurrency": 10},
            }
        )
    )
    global_cfg = read_global_config()
    assert global_cfg.index_model == "openai/qwen-flash"
    assert global_cfg.index_reasoning_effort == "low"
    assert global_cfg.compile_profile == "fast"
    assert global_cfg.compile_concurrency == 10
    assert global_cfg.document_summary_concurrency == 6
    assert global_cfg.model_policy == {"concurrency": 10}

    kb_dir = tmp_path / "kb"
    initialize_kb(kb_dir, model="openai/main-model", seed_environment=False)
    inherited = read_kb_config(kb_dir)
    assert inherited.index_model == "openai/qwen-flash"
    assert inherited.compile_profile == "fast"
    assert inherited.sources["compile_concurrency"] == "global"

    apply_kb_config_patch(
        kb_dir,
        KbConfigPatchRequest(
            kb="kb",
            config={
                "compile_profile": "standard",
                "compile_concurrency": 6,
                "index_model": None,
            },
        ),
    )
    overridden = read_kb_config(kb_dir)
    assert overridden.compile_profile == "standard"
    assert overridden.sources["compile_profile"] == "kb"
    assert overridden.compile_concurrency == 6
    # Explicit null reverts to inherited global value
    assert overridden.index_model == "openai/qwen-flash"
    assert overridden.sources["index_model"] == "global"


def test_retry_source_allocates_fresh_budget_when_previous_deadline_expired(
    tmp_path: Path, monkeypatch
):
    """Manual source retry must not bind to an already-expired persisted budget."""
    from ultrakb import config
    from ultrakb.application.documents import import_document
    from ultrakb.application.knowledge_bases import initialize_kb
    from ultrakb.application.source_retry import retry_source
    from ultrakb.storage.coordination import storage_stage
    from ultrakb.storage.database import open_database
    from ultrakb.storage.execution_store import ExecutionStore

    gdir = tmp_path / "gcfg"
    monkeypatch.setattr(config, "GLOBAL_CONFIG_DIR", gdir)
    monkeypatch.setattr(config, "GLOBAL_CONFIG_PATH", gdir / "global.yaml")
    monkeypatch.setattr(config, "GLOBAL_CONFIG_LOCK_PATH", gdir / "global.lock")

    kb_dir = tmp_path / "kb"
    initialize_kb(kb_dir, model="openai/gpt-4o-mini", seed_environment=False)
    doc = tmp_path / "note.md"
    doc.write_text("# Retry Test\n\nContent for manual retry after expired budget.\n")

    from stream_transport import StreamTransport

    error_body = {"error": {"message": "temporary 503"}}
    with StreamTransport(
        [
            error_body,
            {
                "content": json.dumps(
                    {
                        "description": "Retry Test",
                        "content": "Content for manual retry after expired budget.",
                    }
                )
            },
            {"content": json.dumps({"concepts": [], "entities": []})},
        ],
        statuses=[503, 200, 200],
    ) as service:
        (kb_dir / ".env").write_text(f"LLM_API_KEY=test-key\nOPENAI_API_BASE={service.url}\n")
        cfg_path = kb_dir / ".ultrakb/config.yaml"
        cfg = config.load_config(cfg_path)
        cfg.update(
            model="openai/gpt-4o-mini",
            model_policy={"retries": 0, "deadline_seconds": 30},
            model_capacity={"max_input_tokens": 65536, "tokenizer_model": "gpt-4o-mini"},
        )
        config.save_config(cfg_path, cfg)

        first = import_document(kb_dir, doc)
        assert first.status in {"failed", "blocked"}, first.message

        # Force the previous budget's deadline into the past to mirror an expired run.
        with open_database(kb_dir, read_only=True) as db:
            identity = db.identity
        old_exec_id = ExecutionStore(kb_dir, identity).source_execution(first.source_revision_id)
        assert old_exec_id is not None
        old_budget_id = ExecutionStore(kb_dir, identity).execution(old_exec_id).model_budget_id
        with storage_stage(kb_dir, identity) as db, db.transaction() as conn:
            conn.execute(
                "UPDATE ukb_model_budgets SET deadline_at = ? WHERE model_budget_id = ?",
                (time.time() - 600, old_budget_id),
            )

        retried = retry_source(kb_dir, first.source_id)
        assert retried.status == "added", retried.message
        new_exec_id = ExecutionStore(kb_dir, identity).source_execution(first.source_revision_id)
        assert new_exec_id is not None
        new_budget_id = ExecutionStore(kb_dir, identity).execution(new_exec_id).model_budget_id
        assert new_budget_id != old_budget_id
