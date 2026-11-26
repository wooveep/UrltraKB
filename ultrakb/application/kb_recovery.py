"""Shared KB diagnosis and SQLite WAL/SHM recovery use cases.

All recovery mutations and ``repair_marker`` cleanups execute while holding
canonical UltraKB lifecycle and write leases, without relying on private
storage or lock internals.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from ultrakb.application.repair import inspect_knowledge_base, repair_knowledge_base
from ultrakb.lifecycle import exclusive_lifecycle
from ultrakb.locks import durable_unlink, file_write_lock, sync_file_and_parents
from ultrakb.mutation import repair_marker
from ultrakb.storage.database import (
    FORMAT,
    FORMAT_VERSION,
    StorageFormatError,
    database_path,
    open_database,
    require_sqlite,
)

_MISSING_WAL = (
    "缺少 kb.sqlite-wal，可能包含尚未写入主库的已提交内容。"
    "请找回原 WAL 文件，或在新目录中从已验证备份恢复。"
)


def _check_integrity(connection: sqlite3.Connection) -> tuple[bool, str]:
    messages = [str(row[0]) for row in connection.execute("PRAGMA integrity_check") if row]
    return messages == ["ok"], "; ".join(messages) if messages else "empty integrity result"


def check_sqlite_integrity_readonly(db_path: Path) -> tuple[bool, str]:
    """Run ``PRAGMA integrity_check`` against ``db_path`` in immutable read-only mode."""
    conn = sqlite3.connect(
        f"{db_path.as_uri()}?mode=ro&immutable=1",
        uri=True,
        isolation_level=None,
    )
    try:
        return _check_integrity(conn)
    except sqlite3.Error as exc:
        return False, str(exc)
    finally:
        conn.close()


def _verify_ultrakb_meta(connection: sqlite3.Connection) -> None:
    try:
        row = connection.execute(
            "SELECT format, format_version, kb_id, generation FROM ukb_meta WHERE singleton = 1"
        ).fetchone()
    except sqlite3.Error as exc:
        raise StorageFormatError(f"Unsupported knowledge-base storage metadata: {exc}") from exc

    if row is None:
        raise StorageFormatError("Missing UltraKB metadata header in kb.sqlite")
    fmt, fmt_version, kb_id, generation = row
    if (
        fmt != FORMAT
        or type(fmt_version) is not int
        or fmt_version != FORMAT_VERSION
        or not isinstance(kb_id, str)
        or not kb_id
        or not isinstance(generation, str)
        or not generation
    ):
        raise StorageFormatError(
            "Unsupported knowledge-base storage format; refusing to rebuild WAL/SHM"
        )


def _has_storage_symlink(db_path: Path, wal_path: Path, shm_path: Path) -> bool:
    return (
        db_path.is_symlink()
        or db_path.parent.is_symlink()
        or wal_path.is_symlink()
        or shm_path.is_symlink()
    )


def _configure_preserve_wal(conn: sqlite3.Connection) -> None:
    flag = getattr(sqlite3, "SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE", None)
    configure = getattr(conn, "setconfig", None)
    inspect = getattr(conn, "getconfig", None)
    if flag is None or not callable(configure) or not callable(inspect):
        raise StorageFormatError("SQLite bindings must support disabling last-close checkpoints")
    try:
        configure(flag, True)
        if inspect(flag) is not True:
            raise StorageFormatError("The SQLite runtime cannot preserve WAL on client close")
    except sqlite3.Error as exc:
        raise StorageFormatError(
            "The SQLite runtime cannot control client-close checkpoints"
        ) from exc


def diagnose_kb(kb_dir: Path) -> dict[str, Any]:
    """Inspect a knowledge base directory without mutating storage files."""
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
    symlink_violation = _has_storage_symlink(db_path, wal_path, shm_path)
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
        integrity_ok, integrity_detail = check_sqlite_integrity_readonly(db_path)
        if not wal_exists:
            guidance.append(_MISSING_WAL)
        elif integrity_ok:
            recoverable_wal_shm = True
            guidance.append(
                "主库初步校验通过，且 WAL 文件仍在。可验证包含 WAL 的数据库并重建 SHM。"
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
            integrity_ok, integrity_detail = check_sqlite_integrity_readonly(db_path)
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


def _rebuild_wal_shm_locked(root: Path) -> tuple[bool, list[str]]:
    db_path = database_path(root)
    wal_path = Path(str(db_path) + "-wal")
    shm_path = Path(str(db_path) + "-shm")
    if not db_path.is_file():
        raise ValueError("Missing .ultrakb/kb.sqlite")
    if _has_storage_symlink(db_path, wal_path, shm_path):
        raise ValueError("Refusing to recover symlinked SQLite storage files")
    if not wal_path.is_file():
        raise StorageFormatError(_MISSING_WAL)

    require_sqlite()
    # Opening SQLite reconstructs the shared-memory index from its existing WAL.
    # Keep the journal intact and verify the live snapshot that includes its commits.
    conn = sqlite3.connect(f"{db_path.as_uri()}?mode=rw", uri=True, isolation_level=None)
    try:
        _configure_preserve_wal(conn)
        mode_row = conn.execute("PRAGMA journal_mode").fetchone()
        if mode_row is None or str(mode_row[0]).lower() != "wal":
            raise StorageFormatError("Database is not in WAL mode")
        _verify_ultrakb_meta(conn)
        integrity_ok, detail = _check_integrity(conn)
        if not integrity_ok:
            raise StorageFormatError(f"PRAGMA integrity_check failed: {detail}")
    except sqlite3.Error as exc:
        raise StorageFormatError("Could not validate the database with its WAL") from exc
    finally:
        conn.close()

    with open_database(root, read_only=True):
        pass
    sync_file_and_parents(shm_path, ancestor=root)
    return True, ["已校验包含现有 WAL 的数据库并重建 SHM。"]


def rebuild_wal_shm(kb_dir: Path) -> tuple[bool, list[str]]:
    """Rebuild shared memory from the existing WAL under KB exclusive leases."""
    root = kb_dir.expanduser().resolve()
    db_path = database_path(root)
    wal_path = Path(str(db_path) + "-wal")
    shm_path = Path(str(db_path) + "-shm")
    if not db_path.is_file():
        raise ValueError("Missing .ultrakb/kb.sqlite")
    if _has_storage_symlink(db_path, wal_path, shm_path):
        raise ValueError("Refusing to recover symlinked SQLite storage files")

    with exclusive_lifecycle(root), file_write_lock(root / ".ultrakb" / "ingest.lock"):
        return _rebuild_wal_shm_locked(root)


def recover_kb(
    kb_dir: Path,
    *,
    rebuild_wal_shm: bool = False,
    run_repair: bool = True,
) -> dict[str, Any]:
    """Execute KB recovery and ``repair_marker`` cleanup while holding KB write leases."""
    root = kb_dir.expanduser().resolve()
    db_path = database_path(root)
    wal_path = Path(str(db_path) + "-wal")
    shm_path = Path(str(db_path) + "-shm")
    if not db_path.is_file():
        raise ValueError("Missing .ultrakb/kb.sqlite")
    if _has_storage_symlink(db_path, wal_path, shm_path):
        raise ValueError("Refusing to recover symlinked SQLite storage files")

    messages: list[str] = []
    issues: list[str] = []
    wal_shm_rebuilt = False
    integrity_ok: bool | None = None
    projection_status: str | None = None

    with exclusive_lifecycle(root), file_write_lock(root / ".ultrakb" / "ingest.lock"):
        if rebuild_wal_shm and (not wal_path.is_file() or not shm_path.is_file()):
            wal_shm_rebuilt, wal_msgs = _rebuild_wal_shm_locked(root)
            messages.extend(wal_msgs)
            integrity_ok = True

        repaired = wal_shm_rebuilt
        needs_upgrade = False
        if run_repair:
            with open_database(root, read_only=True) as db:
                needs_upgrade = db.needs_upgrade
        if run_repair and needs_upgrade:
            messages.append("请重新打开知识库完成升级，再执行需要写入数据库的修复。")
        elif run_repair:
            result = repair_knowledge_base(root)
            repaired = repaired or result.repaired
            messages.extend(result.recovery)
            issues.extend(result.issues)
            projection_status = result.projection_status
            if result.repaired:
                durable_unlink(repair_marker(root), missing_ok=True)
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


__all__ = [
    "check_sqlite_integrity_readonly",
    "diagnose_kb",
    "rebuild_wal_shm",
    "recover_kb",
]
