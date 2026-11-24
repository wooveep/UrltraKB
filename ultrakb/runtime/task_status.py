"""Shared, readable task status for runtime APIs, Sidecar events, and UI shells.

Sunk from ``ultrakb.desktop.task_status`` into ``ultrakb.runtime`` to eliminate
Qt/desktop coupling.
"""

from __future__ import annotations

import importlib
import json
import sqlite3
from pathlib import Path
from typing import Any

STATES: dict[str, str] = {
    "queued": "排队中",
    "waiting": "等待知识库",
    "running": "执行中",
    "stopping": "正在安全停止",
    "completed": "完成",
    "partial": "部分完成",
    "failed": "失败",
    "stopped": "已停止",
    "interrupted": "意外中断",
    "blocked": "需要修复",
}
OPERATIONS: dict[str, str] = {
    "SavePage": "保存页面",
    "AskQuestion": "问答",
    "ContinueConversation": "对话",
    "ImportFile": "导入资料",
    "ImportUrl": "导入网址",
    "RemoveDocument": "移除资料",
    "RecompileDocument": "重新生成知识",
    "RetrySource": "重试资料",
    "RetryWorksheet": "重试工作表",
    "ReprocessDocument": "重新处理资料",
    "DeleteConversation": "删除对话",
    "ExportConversation": "导出对话",
    "CheckKnowledge": "知识检查与修复",
    "RunPendingJob": "处理待完成内容",
}
STAGES: dict[str, str] = {
    **STATES,
    "preparing": "准备资料",
    "converting": "转换与识别资料",
    "indexing": "建立长文索引",
    "compiling": "编译摘要、概念与实体",
    "committed": "已保存到知识库",
    "answering": "查阅知识库并整理回答",
    "retrieving": "检索相关内容",
    "reading": "阅读依据",
    "saving": "保存结果",
    "waiting-input": "等待文件稳定",
    "results-confirmed": "已确认结果",
    "input-returned-to-watch": "输入仍在变化，已交回监听补查",
}


def task_progress(task: Any, stage_label: str | None = None) -> str:
    from ultrakb.runtime.records import TERMINAL

    if task.pending_stops:
        return "停止信号等待确认；自动派发已暂停，可再次确认停止。"
    label = stage_label or STAGES.get(task.stage, "正在处理")
    if task.state not in TERMINAL:
        return label
    units = [unit for result in task.results for unit in result.import_units]
    incomplete = [unit for unit in units if unit.status not in {"completed", "empty", "retired"}]
    parts: list[str] = []
    if any("indexing" in unit.completed_stages for unit in incomplete):
        parts.append("索引已完成，知识编译未完成；已保留重试进度")
    reasons = {
        "ModelBudgetExceeded": "模型调用已达到任务上限",
        "ModelDeadlineExceeded": "任务时限已到",
        "LockCancelled": "已安全停止",
        "CancelledError": "已安全停止",
        "CompilationIncomplete": "原文读取或知识编译尚未完成",
    }
    for unit in incomplete:
        reason = reasons.get(unit.error_type)
        if reason and reason not in parts:
            parts.append(reason)
    if parts:
        return "；".join(parts)
    return "执行未完成，可查看详情并重试" if task.error else label


def task_counts(task: Any) -> str:
    return (
        f"已处理 {len(task.results)} / {task.total} · 成功 {task.succeeded} · "
        f"跳过 {task.skipped} · 失败 {task.failed} · 未完成 {task.unfinished}"
    )


def processing_progress_title(task: Any) -> str:
    documents = {
        "ImportFile",
        "ImportUrl",
        "RecompileDocument",
        "ReprocessDocument",
        "RetrySource",
        "RetryWorksheet",
    }
    return "资料处理进度" if task.operation in documents else "任务处理进度"


def pending_item_status(task: Any, index: int) -> str:
    """Only the first unconfirmed unit can be active in a sequential batch."""
    from ultrakb.runtime.records import TERMINAL

    current = index == len(task.results)
    if task.pending_stops:
        return "停止信号等待确认；自动派发已暂停。"
    if task.state == "interrupted" and current:
        return "结果未确认；请核对保留成果，不能当作未执行。"
    if task.state in TERMINAL:
        return "未执行；本批已停止，不会自动续跑。"
    stopping = task.state == "stopping" or task.stop_requested
    if current:
        if stopping:
            return "正在安全停止，等待资源清理与结果确认。"
        if task.state == "waiting":
            return "等待知识库可用，随后继续处理。"
        if task.state == "running":
            return f"正在执行 · {task_progress(task)}；结果尚未确认。"
    if stopping:
        return "尚未执行；已请求停止，不会自动开始。"
    return "等待执行。"


def current_source(task: Any) -> str:
    return Path(task.current_source).name if task.current_source else ""


def needs_attention(task: Any) -> bool:
    from ultrakb.runtime.records import TERMINAL

    return (
        bool(task.pending_stops)
        or task.state in TERMINAL
        and (task.state != "completed" or any(r.quality or r.unfinished for r in task.results))
    )


def serialize_task_view(task: Any) -> dict[str, Any]:
    """Serialize a ``TaskView`` with localized status, stage, and progress labels."""
    return {
        **task.summary(),
        "succeeded": task.succeeded,
        "skipped": task.skipped,
        "failed": task.failed,
        "unfinished": task.unfinished,
        "state_label": STATES.get(task.state, task.state),
        "stage_label": STAGES.get(task.stage, task.stage),
        "operation_label": OPERATIONS.get(task.operation, task.operation),
        "progress_label": task_progress(task),
        "counts_label": task_counts(task),
        "current_source_name": current_source(task),
        "needs_attention": needs_attention(task),
    }


def read_source_diagnostics(kb_dir: Path, source_id: str) -> dict[str, Any]:
    """Safely probe ``ultrakb.storage.diagnostics_store`` or SQLite tables if available."""
    try:
        mod = importlib.import_module("ultrakb.storage.diagnostics_store")
    except ModuleNotFoundError:
        mod = None
    if mod is not None:
        from ultrakb.storage.database import open_database

        try:
            with open_database(kb_dir, read_only=True) as db:
                identity = db.identity
            store_cls = getattr(mod, "DiagnosticsStore", None)
            if store_cls is not None:
                store = store_cls(kb_dir, identity)
                diags_fn = getattr(store, "list_diagnostics", None) or getattr(
                    store, "for_source", None
                )
                deferred_fn = getattr(store, "list_deferred_pages", None)
                diags = list(diags_fn(source_id)) if callable(diags_fn) else []
                deferred = list(deferred_fn(source_id)) if callable(deferred_fn) else []
                return {
                    "source_id": source_id,
                    "diagnostics": [d.to_dict() if hasattr(d, "to_dict") else d for d in diags],
                    "deferred_pages": [
                        p.to_dict() if hasattr(p, "to_dict") else p for p in deferred
                    ],
                    "storage_available": True,
                }
        except Exception:
            pass

    db_path = kb_dir / ".ultrakb" / "kb.sqlite"
    diagnostics: list[dict[str, Any]] = []
    deferred_pages: list[dict[str, Any]] = []
    storage_available = False
    if db_path.is_file():
        try:
            conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            try:
                tables = {
                    r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }
                if "ukb_ingest_diagnostics" in tables:
                    storage_available = True
                    for row in conn.execute(
                        "SELECT * FROM ukb_ingest_diagnostics WHERE source_id = ?", (source_id,)
                    ):
                        item = dict(row)
                        if isinstance(item.get("payload"), str):
                            try:
                                item["payload"] = json.loads(item["payload"])
                            except ValueError:
                                pass
                        diagnostics.append(item)
                if "ukb_deferred_pages" in tables:
                    storage_available = True
                    deferred_pages = [
                        dict(r)
                        for r in conn.execute(
                            "SELECT * FROM ukb_deferred_pages WHERE source_id = ?", (source_id,)
                        )
                    ]
            finally:
                conn.close()
        except sqlite3.Error:
            pass
    return {
        "source_id": source_id,
        "diagnostics": diagnostics,
        "deferred_pages": deferred_pages,
        "storage_available": storage_available,
    }


__all__ = [
    "OPERATIONS",
    "STAGES",
    "STATES",
    "current_source",
    "needs_attention",
    "pending_item_status",
    "processing_progress_title",
    "read_source_diagnostics",
    "serialize_task_view",
    "task_counts",
    "task_progress",
]
