"""Shared, readable task status for runtime APIs, Sidecar events, and UI shells.

Owned by ``ultrakb.runtime`` without GUI or Qt coupling.
"""

from __future__ import annotations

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
    """Read structured diagnostics and deferred pages via :class:`DiagnosticsStore`."""
    from ultrakb.storage.database import open_database
    from ultrakb.storage.diagnostics_store import DiagnosticsStore

    try:
        with open_database(kb_dir, read_only=True) as db:
            identity = db.identity
        store = DiagnosticsStore(kb_dir, identity)
        summary = store.source_summary(source_id)
        return {
            **summary,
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
        "counts": {
            "hard_error": sum(1 for d in diagnostics if d.get("severity") == "hard_error"),
            "auto_repaired": sum(1 for d in diagnostics if d.get("severity") == "auto_repaired"),
            "soft_warning": sum(1 for d in diagnostics if d.get("severity") == "soft_warning"),
            "deferred_pending": sum(
                1 for p in deferred_pages if p.get("status", "pending") == "pending"
            ),
        },
        "storage_available": storage_available,
    }


_KNOWLEDGE_STATES: dict[str, str] = {
    "started": "执行中",
    "stopping": "正在安全停止",
    "completed": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
    "interrupted": "已中断",
    "reused": "已复用",
}
_KNOWLEDGE_STAGES: dict[str, str] = {
    "import.freeze.v1": "固定导入输入",
    "import.preflight.v1": "检查原文内容",
    "import.admit.v1": "接纳原件",
    "import.process.v1": "转换与解析",
    "import.reprocess.v1": "重新处理保留原件",
    "workbook.inventory.v1": "读取工作表清单",
    "worksheet.normalize.v1": "整理工作表原文",
    "worksheet.validate.v1": "校验工作表内容",
    "import.retain_original.v1": "保留原件和原图",
    "compile.inputs.v1": "准备编译输入",
    "compile.generate.v1": "生成知识",
    "compile.validate.v1": "校验知识",
    "compile.persist.v1": "保存候选成果",
    "knowledge.publish.v1": "发布知识",
    "wiki.sync.v1": "同步工作副本",
    "session.export.v1": "导出对话原文",
    "execution.cleanup.v1": "清理与收尾",
    "model_request.v1": "模型请求",
}


def _usage_lines(label: str, usage: Any) -> list[str]:
    if usage is None:
        return [f"{label}：尚无记录"]
    return [
        f"{label} · 已知发送：{usage.actual_sends} · 发送未知：{usage.send_unknown}",
        f"已知输入：{usage.input_total} token · 已知输出：{usage.output_total} token",
        f"用量未知请求：{usage.unknown_requests} · 尚未结束：{usage.in_flight_requests}",
    ]


def detail_text(detail: Any) -> str:
    """Format a KnowledgeTaskDetail record as readable multi-line Chinese text."""
    task, budget, execution = detail.task, detail.task.budget, detail.execution
    lines = [
        f"本次执行状态：{_KNOWLEDGE_STATES.get(execution.state, execution.state)}",
        f"任务最新状态：{_KNOWLEDGE_STATES.get(task.state, task.state)}",
        f"开始：{execution.started_at} · 结束：{execution.ended_at or '未记录'}",
        f"预算已用：{budget.used} · "
        f"剩余：{budget.remaining if budget.remaining is not None else '未设上限'}",
        *_usage_lines("本次执行", detail.execution_usage),
        *_usage_lines("任务累计", task.usage),
        "",
        "当前阶段页（父子阶段耗时不可相加作为任务耗时）：",
    ]
    if execution.application_task_id is not None:
        lines[0:0] = [
            f"应用任务：{execution.application_task_id}",
            f"工作单元：{execution.application_unit_id or '未记录'}",
            *(
                [f"重试来源任务：{execution.parent_application_task_id}"]
                if execution.parent_application_task_id is not None
                else []
            ),
        ]
    for stage in detail.stages:
        elapsed = (
            f"{stage.duration_seconds:.3f} 秒" if stage.duration_seconds is not None else "未知"
        )
        lines.append(
            f"{_KNOWLEDGE_STAGES.get(stage.stage_code, stage.stage_code)} · "
            f"{_KNOWLEDGE_STATES.get(stage.state, stage.state)} · 耗时 {elapsed}"
        )
    lines.extend(
        ["", f"当前请求页：{len(detail.requests)} 条；发布页：{len(detail.publications)} 条。"]
    )
    projection_labels = {
        "pending": "待同步",
        "paused": "外部编辑已暂停同步",
        "conflict": "同步冲突",
        "synced": "已同步",
        "superseded": "已被后续发布取代",
        "not_recorded": "未记录同步状态",
    }
    for publication in detail.publications:
        status = projection_labels[publication.projection_status]
        if publication.projection_details == "retired":
            status += " · 同步明细已回收"
        lines.append(f"{publication.published_at} · {status}")
    lines.extend(
        [
            "",
            "此页有后续记录。" if not detail.coverage["page_complete"] else "此页没有后续记录。",
            "非模型阶段覆盖：部分；资源采样和价格：未记录。未知用量不代表免费。",
            f"统计时点：{detail.statistics_at} · 导出版本：{detail.schema_version}",
        ]
    )
    if detail.coverage.get("storage_costs_retired"):
        lines.append("部分详细观测已归档；核心阶段、用量和成果仍保留。")
    if detail.coverage.get("compiler_diagnostics") == "partial":
        lines.append("部分诊断载荷已归档；核心成果和用量仍保留。")
    return "\n".join(lines)


def stage_text(detail: Any) -> str:
    """Format a KnowledgeStageDetail record as readable multi-line Chinese text."""
    stage, original = detail.stage, detail.stage.input
    lines = [
        f"阶段：{_KNOWLEDGE_STAGES.get(stage.stage_code, stage.stage_code)}",
        f"状态：{_KNOWLEDGE_STATES.get(stage.state, stage.state)}",
        f"工作项序号：{stage.ordinal if stage.ordinal is not None else '未记录'}",
        f"开始：{stage.started_at} · 结束：{stage.ended_at or '未记录'}",
        f"失败原因代码：{stage.error_code or '无记录'}",
    ]
    if original is not None:
        lines += [
            f"资料：{original.name} · 原件大小：{original.original_bytes} 字节",
            f"资料修订序号：{original.source_ordinal}",
            f"处理单元：{original.unit_label or original.document_name or '尚未关联'}",
        ]
    else:
        lines.append(
            "保留输入描述暂不可用。" if stage.input_unavailable_reason else "尚未关联资料。"
        )
    if stage.observation is not None and stage.observation.input is not None:
        observed = stage.observation.input
        lines.append(f"观测输入：{observed.input_name or '未记录名称'}")
        if observed.input_bytes is not None:
            lines.append(f"输入大小：{observed.input_bytes} 字节")
        if observed.unit_label is not None:
            lines.append(f"工作表：{observed.unit_label}")
        if observed.item_count is not None:
            unit = {"pages": "页", "cells": "单元格", "tokens": "token", "items": "项"}
            lines.append(f"输入规模：{observed.item_count} {unit.get(observed.item_kind, '项')}")
    costs = stage.observation.storage if stage.observation is not None else None
    if costs is not None:
        lines += [
            "",
            "内置存储调用的观测范围；嵌套观测单列：",
            f"写事务：{costs.writer_attempts} 次 · 提交 {costs.writer_commits} · "
            f"回滚 {costs.writer_rollbacks} · 未确认 {costs.writer_errors}",
            f"写者等待：{costs.writer_wait_seconds:.6f} 秒 · "
            f"持锁：{costs.writer_hold_seconds:.6f} 秒 · "
            f"最长持锁：{costs.writer_max_hold_seconds:.6f} 秒",
            f"Blob 已知读取：{costs.blob_read_bytes} 字节 · "
            f"已确认写入：{costs.blob_write_bytes} 字节 · 去重命中：{costs.blob_dedup_hits}",
        ]
        if costs.blob_read_errors or costs.blob_write_errors:
            lines.append("出错的 Blob 操作可能包含尚无法确认的部分字节。")
    elif stage.observation_coverage == "retired":
        lines.append("此阶段详细观测已归档；核心阶段和用量仍保留。")
    else:
        lines.append("此阶段尚无独立的存储成本记录。")
    scope = "处理单元" if detail.usage_scope == "unit" else "资料"
    lines += [
        "",
        f"以下用量范围：该{scope}。",
        *_usage_lines("本次执行", detail.current_usage),
        *_usage_lines("历史累计", detail.cumulative_usage),
        "",
        f"此阶段直接关联的请求页：{len(detail.requests)} 条。",
    ]
    for request in detail.requests:
        lines.append(
            f"{request.model} · {_KNOWLEDGE_STATES.get(request.state, request.state)} · "
            f"发送：{request.send_status} · "
            f"输入：{request.input_total if request.input_total is not None else '未知'} · "
            f"输出：{request.output_total if request.output_total is not None else '未知'}"
        )
    lines += [
        "还有后续请求。" if detail.requests_after is not None else "此阶段请求已到末页。",
        f"统计时点：{detail.statistics_at} · 导出版本：{detail.schema_version}",
    ]
    return "\n".join(lines)


__all__ = [
    "OPERATIONS",
    "STAGES",
    "STATES",
    "current_source",
    "detail_text",
    "needs_attention",
    "pending_item_status",
    "processing_progress_title",
    "read_source_diagnostics",
    "serialize_task_view",
    "stage_text",
    "task_counts",
    "task_progress",
]
