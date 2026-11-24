"""Sidecar admin routes: batch removal preview, KB diagnosis/recovery, citation verify."""

from __future__ import annotations

import asyncio
import os
import sqlite3
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from ultrakb.api_helpers import _resolve_kb, require_bearer_token
from ultrakb.api_views import resolve_api_scope
from ultrakb.application.answer_citations import citation_targets, read_answer_reference
from ultrakb.application.batch_removal import preview_batch_removal
from ultrakb.application.document_actions import DocumentIdentity
from ultrakb.application.repair import inspect_knowledge_base, repair_knowledge_base
from ultrakb.config import resolve_kb_alias
from ultrakb.locks import _fsync_directory
from ultrakb.mutation import repair_marker
from ultrakb.storage.database import StorageFormatError, _preserve_wal, _validate, database_path

admin_router = APIRouter(dependencies=[Depends(require_bearer_token)])


class BatchRemovePreviewRequest(BaseModel):
    kb: str = Field(..., min_length=1)
    source_ids: list[str] = Field(..., min_length=1)
    view_id: str | None = None
    keep_raw: bool = False
    keep_empty: bool = False


class KbTargetRequest(BaseModel):
    kb: str | None = None
    path: str | None = None


class KbRecoverRequest(KbTargetRequest):
    rebuild_wal_shm: bool = False
    run_repair: bool = True


class CitationExtractRequest(BaseModel):
    markdown: str = Field(..., min_length=1)


class CitationVerifyRequest(BaseModel):
    kb: str = Field(..., min_length=1)
    reference: dict[str, Any]
    historical_unknown: bool = False


def _resolve_admin_kb_dir(kb: str | None, path: str | None) -> Path:
    if path is not None and path.strip():
        candidate = Path(path).expanduser()
        if not candidate.is_absolute():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="KB path must be an absolute directory",
            )
        return candidate.resolve()
    if kb is not None and kb.strip():
        try:
            return resolve_kb_alias(kb)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Either 'kb' or absolute 'path' is required",
    )


def _check_sqlite_integrity_readonly(db_path: Path) -> tuple[bool, str]:
    conn = sqlite3.connect(
        f"{db_path.as_uri()}?mode=ro&immutable=1",
        uri=True,
        isolation_level=None,
    )
    try:
        rows = conn.execute("PRAGMA integrity_check").fetchall()
        messages = [str(row[0]) for row in rows if row]
        ok = messages == ["ok"]
        return ok, "; ".join(messages) if messages else "empty integrity result"
    except sqlite3.Error as exc:
        return False, str(exc)
    finally:
        conn.close()


def _diagnose_kb_sync(kb_dir: Path) -> dict[str, Any]:
    root = kb_dir.expanduser().resolve()
    db_path = database_path(root)
    wal_path = Path(str(db_path) + "-wal")
    shm_path = Path(str(db_path) + "-shm")
    marker = repair_marker(root)
    journal_dir = root / ".ultrakb" / "journal"
    journals = sorted(p.name for p in journal_dir.glob("*.json")) if journal_dir.is_dir() else []

    issues: list[str] = []
    guidance: list[str] = []
    db_exists = db_path.is_file()
    wal_exists = wal_path.is_file()
    shm_exists = shm_path.is_file()
    symlink_violation = (
        db_path.is_symlink()
        or db_path.parent.is_symlink()
        or wal_path.is_symlink()
        or shm_path.is_symlink()
    )
    missing_wal_shm = db_exists and (not wal_exists or not shm_exists)
    integrity_ok: bool | None = None
    integrity_detail: str | None = None
    recoverable_wal_shm = False
    needs_repair = marker.exists() or bool(journals)
    structural_report: str | None = None
    pages_count = 0

    if not db_exists:
        issues.append("未找到主存储数据库 .ultrakb/kb.sqlite")
        guidance.append("请确认所选目录为有效的 UltraKB 知识库目录，或从备份恢复。")
    elif symlink_violation:
        issues.append("检测到数据库或 WAL/SHM 协调文件为符号链接，已拒绝自动修复")
        guidance.append("请移除符号链接并恢复真实文件后重试。")
    elif missing_wal_shm:
        needs_repair = True
        missing_names = [
            name
            for name, present in (("kb.sqlite-wal", wal_exists), ("kb.sqlite-shm", shm_exists))
            if not present
        ]
        issues.append(f"缺少 SQLite WAL 协调文件：{', '.join(missing_names)}")
        integrity_ok, integrity_detail = _check_sqlite_integrity_readonly(db_path)
        if integrity_ok:
            recoverable_wal_shm = True
            guidance.append(
                "主库文件一致性校验通过（PRAGMA integrity_check = ok），"
                "可执行一键安全恢复以重建 WAL/SHM 协调文件。"
            )
        else:
            guidance.append(
                f"主库文件一致性校验未通过（{integrity_detail}），请优先使用已验证备份恢复。"
            )
    else:
        try:
            diag = inspect_knowledge_base(root)
            needs_repair = needs_repair or diag.needs_repair
            journals = list(diag.journals)
            issues.extend(diag.issues)
            structural_report = diag.structural_report
            pages_count = len(diag.pages)
            integrity_ok = True
            integrity_detail = "ok"
            if needs_repair:
                guidance.append("检测到待修复标记或未完成日志，建议执行安全修复。")
            else:
                guidance.append("知识库状态正常，无需修复。")
        except StorageFormatError as exc:
            needs_repair = True
            issues.append(str(exc))
            integrity_ok, integrity_detail = _check_sqlite_integrity_readonly(db_path)
            guidance.append("知识库存储无法直接打开，请查看诊断信息并确认是否需要恢复备份。")
        except Exception as exc:
            needs_repair = True
            issues.append(f"诊断检查失败（{type(exc).__name__}）：{exc}")

    return {
        "kb_dir": str(root),
        "healthy": not needs_repair and not issues and not missing_wal_shm and db_exists,
        "needs_repair": needs_repair,
        "db_exists": db_exists,
        "wal_exists": wal_exists,
        "shm_exists": shm_exists,
        "missing_wal_shm": missing_wal_shm,
        "recoverable_wal_shm": recoverable_wal_shm,
        "symlink_violation": symlink_violation,
        "repair_marker_present": marker.exists(),
        "integrity_ok": integrity_ok,
        "integrity_detail": integrity_detail,
        "journals": journals,
        "pages_count": pages_count,
        "structural_report": structural_report,
        "issues": issues,
        "guidance": guidance,
    }


def _rebuild_wal_shm_sync(kb_dir: Path) -> tuple[bool, list[str]]:
    root = kb_dir.expanduser().resolve()
    db_path = database_path(root)
    wal_path = Path(str(db_path) + "-wal")
    shm_path = Path(str(db_path) + "-shm")
    if not db_path.is_file():
        raise ValueError("Missing .ultrakb/kb.sqlite")
    if (
        db_path.is_symlink()
        or db_path.parent.is_symlink()
        or wal_path.is_symlink()
        or shm_path.is_symlink()
    ):
        raise ValueError("Refusing to recover symlinked SQLite storage files")

    integrity_ok, detail = _check_sqlite_integrity_readonly(db_path)
    if not integrity_ok:
        raise StorageFormatError(f"PRAGMA integrity_check failed: {detail}")

    conn = sqlite3.connect(f"{db_path.as_uri()}?mode=rw", uri=True, isolation_level=None)
    try:
        _preserve_wal(conn)
        _validate(conn, allow_predecessor=True)
        conn.execute("PRAGMA synchronous = FULL")
        mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
        if str(mode).lower() != "wal":
            raise StorageFormatError("Database could not re-enter WAL mode")
        conn.execute("SELECT kb_id FROM ukb_meta WHERE singleton = 1").fetchone()
    finally:
        conn.close()

    for coord in (db_path, wal_path, shm_path):
        if coord.is_file():
            with coord.open("r+b") as handle:
                os.fsync(handle.fileno())
    _fsync_directory(db_path.parent)
    return True, ["PRAGMA integrity_check 通过，已安全重建 WAL/SHM 协调文件。"]


def _recover_kb_sync(
    kb_dir: Path,
    *,
    rebuild_wal_shm: bool,
    run_repair: bool,
) -> dict[str, Any]:
    root = kb_dir.expanduser().resolve()
    db_path = database_path(root)
    wal_path = Path(str(db_path) + "-wal")
    shm_path = Path(str(db_path) + "-shm")
    messages: list[str] = []
    issues: list[str] = []
    wal_shm_rebuilt = False
    integrity_ok: bool | None = None
    projection_status: str | None = None

    if rebuild_wal_shm and (not wal_path.is_file() or not shm_path.is_file()):
        wal_shm_rebuilt, wal_msgs = _rebuild_wal_shm_sync(root)
        messages.extend(wal_msgs)
        integrity_ok = True

    repaired = wal_shm_rebuilt
    if run_repair:
        result = repair_knowledge_base(root)
        repaired = result.repaired
        messages.extend(result.recovery)
        issues.extend(result.issues)
        projection_status = result.projection_status
        if result.repaired:
            repair_marker(root).unlink(missing_ok=True)
            integrity_ok = True

    return {
        "kb_dir": str(root),
        "recovered": repaired and not issues,
        "wal_shm_rebuilt": wal_shm_rebuilt,
        "integrity_ok": integrity_ok,
        "messages": messages,
        "issues": issues,
        "projection_status": projection_status,
    }


@admin_router.post("/api/v1/admin/batch-remove/preview")
async def batch_remove_preview_endpoint(
    request: BatchRemovePreviewRequest,
) -> dict[str, Any]:
    kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
    scope = await resolve_api_scope(kb_dir, request.view_id)
    identities = [DocumentIdentity("source", sid) for sid in request.source_ids]
    try:
        preview = await asyncio.to_thread(
            preview_batch_removal,
            kb_dir,
            identities,
            scope=scope,
            keep_raw=request.keep_raw,
            keep_empty=request.keep_empty,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Batch removal preview failed: {exc}",
        ) from exc
    data = asdict(preview)
    data["encoded_preview"] = preview.encode()
    return data


@admin_router.post("/api/v1/admin/kb/diagnose")
async def kb_diagnose_endpoint(request: KbTargetRequest) -> dict[str, Any]:
    kb_dir = await asyncio.to_thread(_resolve_admin_kb_dir, request.kb, request.path)
    return await asyncio.to_thread(_diagnose_kb_sync, kb_dir)


@admin_router.post("/api/v1/admin/kb/recover")
async def kb_recover_endpoint(request: KbRecoverRequest) -> dict[str, Any]:
    kb_dir = await asyncio.to_thread(_resolve_admin_kb_dir, request.kb, request.path)
    try:
        return await asyncio.to_thread(
            _recover_kb_sync,
            kb_dir,
            rebuild_wal_shm=request.rebuild_wal_shm,
            run_repair=request.run_repair,
        )
    except StorageFormatError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@admin_router.post("/api/v1/admin/citations/extract")
async def citations_extract_endpoint(request: CitationExtractRequest) -> dict[str, Any]:
    targets = citation_targets(request.markdown)
    return {
        "targets": [{"target": raw, "path": normalized} for raw, normalized in targets],
    }


@admin_router.post("/api/v1/admin/citations/verify")
async def citations_verify_endpoint(request: CitationVerifyRequest) -> dict[str, Any]:
    kb_dir = await asyncio.to_thread(_resolve_kb, request.kb)
    try:
        content, note, assets = await asyncio.to_thread(
            read_answer_reference,
            kb_dir,
            request.reference,
            historical_unknown=request.historical_unknown,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {
        "kb": request.kb,
        "content": content,
        "note": note,
        "assets": assets,
    }


__all__ = ["admin_router"]
