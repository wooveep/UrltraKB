"""Persistent store for structured ingest diagnostics and deferred derived pages."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from ultrakb.validation_policy import DiagnosticItem, ValidationSeverity

from .coordination import storage_stage
from .database import DatabaseIdentity
from .execution_store import now


@dataclass(frozen=True)
class StoredDiagnostic:
    """One persisted ``DiagnosticItem`` linked to a KB source and optional unit/execution."""

    diagnostic_id: str
    source_id: str
    item: DiagnosticItem
    created_at: str
    source_revision_id: str | None = None
    unit_id: str | None = None
    unit_revision_id: str | None = None
    execution_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "diagnostic_id": self.diagnostic_id,
            "source_id": self.source_id,
            "source_revision_id": self.source_revision_id,
            "unit_id": self.unit_id,
            "unit_revision_id": self.unit_revision_id,
            "execution_id": self.execution_id,
            "created_at": self.created_at,
            **self.item.to_dict(),
        }


@dataclass(frozen=True)
class DeferredPageRecord:
    """One derived wiki page whose generation was deferred without blocking publication."""

    source_id: str
    page_path: str
    reason_code: str
    reason_message: str
    status: str
    attempts: int
    created_at: str
    updated_at: str
    unit_id: str | None = None
    unit_revision_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "page_path": self.page_path,
            "unit_id": self.unit_id,
            "unit_revision_id": self.unit_revision_id,
            "reason_code": self.reason_code,
            "reason_message": self.reason_message,
            "status": self.status,
            "attempts": self.attempts,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def _row_to_diagnostic(row: tuple[Any, ...]) -> StoredDiagnostic:
    (
        diagnostic_id,
        source_id,
        source_revision_id,
        unit_id,
        unit_revision_id,
        execution_id,
        code,
        severity,
        stage,
        message,
        target_path,
        repair_action,
        recoverable,
        suggested_action,
        created_at,
    ) = row
    item = DiagnosticItem(
        code=code,
        severity=ValidationSeverity(severity),
        stage=stage,
        message=message,
        target_path=target_path,
        repair_action=repair_action,
        recoverable=bool(recoverable),
        suggested_action=suggested_action,
    )
    return StoredDiagnostic(
        diagnostic_id=diagnostic_id,
        source_id=source_id,
        source_revision_id=source_revision_id,
        unit_id=unit_id,
        unit_revision_id=unit_revision_id,
        execution_id=execution_id,
        item=item,
        created_at=created_at,
    )


def _row_to_deferred(row: tuple[Any, ...]) -> DeferredPageRecord:
    (
        source_id,
        page_path,
        unit_id,
        unit_revision_id,
        reason_code,
        reason_message,
        status,
        attempts,
        created_at,
        updated_at,
    ) = row
    return DeferredPageRecord(
        source_id=source_id,
        page_path=page_path,
        unit_id=unit_id,
        unit_revision_id=unit_revision_id,
        reason_code=reason_code,
        reason_message=reason_message,
        status=status,
        attempts=attempts,
        created_at=created_at,
        updated_at=updated_at,
    )


class DiagnosticsStore:
    """Read and write durable ingest diagnostics and deferred derived-page ledgers."""

    def __init__(self, root: Path, identity: DatabaseIdentity) -> None:
        self.root = root.resolve()
        self.identity = identity

    def record_diagnostic(
        self,
        source_id: str,
        item: DiagnosticItem,
        *,
        source_revision_id: str | None = None,
        unit_id: str | None = None,
        unit_revision_id: str | None = None,
        execution_id: str | None = None,
    ) -> StoredDiagnostic:
        return self.record_diagnostics(
            source_id,
            (item,),
            source_revision_id=source_revision_id,
            unit_id=unit_id,
            unit_revision_id=unit_revision_id,
            execution_id=execution_id,
        )[0]

    def record_diagnostics(
        self,
        source_id: str,
        items: Sequence[DiagnosticItem],
        *,
        source_revision_id: str | None = None,
        unit_id: str | None = None,
        unit_revision_id: str | None = None,
        execution_id: str | None = None,
    ) -> tuple[StoredDiagnostic, ...]:
        if not items:
            return ()
        created_at = now()
        records: list[StoredDiagnostic] = []
        with storage_stage(self.root, self.identity) as db, db.transaction() as connection:
            for item in items:
                diagnostic_id = uuid4().hex
                connection.execute(
                    "INSERT INTO ukb_ingest_diagnostics ("
                    "diagnostic_id, source_id, source_revision_id, unit_id, unit_revision_id, "
                    "execution_id, code, severity, stage, message, target_path, repair_action, "
                    "recoverable, suggested_action, created_at"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        diagnostic_id,
                        source_id,
                        source_revision_id,
                        unit_id,
                        unit_revision_id,
                        execution_id,
                        item.code,
                        item.severity.value,
                        item.stage,
                        item.message,
                        item.target_path,
                        item.repair_action,
                        1 if item.recoverable else 0,
                        item.suggested_action,
                        created_at,
                    ),
                )
                records.append(
                    StoredDiagnostic(
                        diagnostic_id=diagnostic_id,
                        source_id=source_id,
                        source_revision_id=source_revision_id,
                        unit_id=unit_id,
                        unit_revision_id=unit_revision_id,
                        execution_id=execution_id,
                        item=item,
                        created_at=created_at,
                    )
                )
        return tuple(records)

    def list_diagnostics(
        self,
        source_id: str | None = None,
        *,
        unit_revision_id: str | None = None,
        severity: ValidationSeverity | str | None = None,
        limit: int = 500,
    ) -> tuple[StoredDiagnostic, ...]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        clauses: list[str] = []
        params: list[Any] = []
        if source_id is not None:
            clauses.append("source_id = ?")
            params.append(source_id)
        if unit_revision_id is not None:
            clauses.append("unit_revision_id = ?")
            params.append(unit_revision_id)
        if severity is not None:
            sev_value = (
                severity.value
                if isinstance(severity, ValidationSeverity)
                else ValidationSeverity(severity).value
            )
            clauses.append("severity = ?")
            params.append(sev_value)
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        sql = (
            "SELECT diagnostic_id, source_id, source_revision_id, unit_id, unit_revision_id, "
            "execution_id, code, severity, stage, message, target_path, repair_action, "
            "recoverable, suggested_action, created_at "
            f"FROM ukb_ingest_diagnostics {where}"
            "ORDER BY created_at DESC, diagnostic_id DESC LIMIT ?"
        )
        params.append(limit)
        with storage_stage(self.root, self.identity, read_only=True) as db:
            rows = db.connection.execute(sql, params).fetchall()
        return tuple(_row_to_diagnostic(row) for row in rows)

    def clear_diagnostics(self, source_id: str, *, unit_revision_id: str | None = None) -> int:
        with storage_stage(self.root, self.identity) as db, db.transaction() as connection:
            if unit_revision_id is not None:
                return connection.execute(
                    "DELETE FROM ukb_ingest_diagnostics "
                    "WHERE source_id = ? AND unit_revision_id = ?",
                    (source_id, unit_revision_id),
                ).rowcount
            return connection.execute(
                "DELETE FROM ukb_ingest_diagnostics WHERE source_id = ?",
                (source_id,),
            ).rowcount

    def record_deferred_page(
        self,
        source_id: str,
        page_path: str,
        *,
        reason_code: str = "page_deferred",
        reason_message: str = "衍生页生成失败，已延后等待补跑",
        unit_id: str | None = None,
        unit_revision_id: str | None = None,
    ) -> DeferredPageRecord:
        return self.record_deferred_pages(
            source_id,
            (page_path,),
            reason_code=reason_code,
            reason_message=reason_message,
            unit_id=unit_id,
            unit_revision_id=unit_revision_id,
        )[0]

    def record_deferred_pages(
        self,
        source_id: str,
        pages: Sequence[str],
        *,
        reason_code: str = "page_deferred",
        reason_message: str = "衍生页生成失败，已延后等待补跑",
        unit_id: str | None = None,
        unit_revision_id: str | None = None,
    ) -> tuple[DeferredPageRecord, ...]:
        if not pages:
            return ()
        timestamp = now()
        unique_pages = tuple(dict.fromkeys(pages))
        records: list[DeferredPageRecord] = []
        with storage_stage(self.root, self.identity) as db, db.transaction() as connection:
            for page_path in unique_pages:
                if not isinstance(page_path, str) or not page_path.strip():
                    raise ValueError("page_path must be a non-empty string")
                connection.execute(
                    "INSERT INTO ukb_deferred_pages ("
                    "source_id, page_path, unit_id, unit_revision_id, reason_code, reason_message, "
                    "status, attempts, created_at, updated_at"
                    ") VALUES (?, ?, ?, ?, ?, ?, 'pending', 1, ?, ?) "
                    "ON CONFLICT(source_id, page_path) DO UPDATE SET "
                    "unit_id = COALESCE(excluded.unit_id, ukb_deferred_pages.unit_id), "
                    "unit_revision_id = COALESCE(excluded.unit_revision_id, "
                    "ukb_deferred_pages.unit_revision_id), "
                    "reason_code = excluded.reason_code, "
                    "reason_message = excluded.reason_message, "
                    "status = 'pending', "
                    "attempts = ukb_deferred_pages.attempts + 1, "
                    "updated_at = excluded.updated_at",
                    (
                        source_id,
                        page_path,
                        unit_id,
                        unit_revision_id,
                        reason_code,
                        reason_message,
                        timestamp,
                        timestamp,
                    ),
                )
                row = connection.execute(
                    "SELECT source_id, page_path, unit_id, unit_revision_id, reason_code, "
                    "reason_message, status, attempts, created_at, updated_at "
                    "FROM ukb_deferred_pages WHERE source_id = ? AND page_path = ?",
                    (source_id, page_path),
                ).fetchone()
                if row is not None:
                    records.append(_row_to_deferred(row))
        return tuple(records)

    def list_deferred_pages(
        self,
        source_id: str | None = None,
        *,
        status: str | None = "pending",
    ) -> tuple[DeferredPageRecord, ...]:
        clauses: list[str] = []
        params: list[Any] = []
        if source_id is not None:
            clauses.append("source_id = ?")
            params.append(source_id)
        if status is not None:
            if status not in {"pending", "resolved", "dismissed"}:
                raise ValueError(f"invalid deferred page status: {status!r}")
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        sql = (
            "SELECT source_id, page_path, unit_id, unit_revision_id, reason_code, "
            "reason_message, status, attempts, created_at, updated_at "
            f"FROM ukb_deferred_pages {where}"
            "ORDER BY source_id, page_path"
        )
        with storage_stage(self.root, self.identity, read_only=True) as db:
            rows = db.connection.execute(sql, params).fetchall()
        return tuple(_row_to_deferred(row) for row in rows)

    def resolve_deferred_page(self, source_id: str, page_path: str) -> bool:
        return self._set_deferred_status(source_id, page_path, "resolved")

    def dismiss_deferred_page(self, source_id: str, page_path: str) -> bool:
        return self._set_deferred_status(source_id, page_path, "dismissed")

    def _set_deferred_status(self, source_id: str, page_path: str, status: str) -> bool:
        timestamp = now()
        with storage_stage(self.root, self.identity) as db, db.transaction() as connection:
            updated = connection.execute(
                "UPDATE ukb_deferred_pages SET status = ?, updated_at = ? "
                "WHERE source_id = ? AND page_path = ?",
                (status, timestamp, source_id, page_path),
            ).rowcount
        return updated > 0

    def resolve_all_deferred_pages(self, source_id: str) -> int:
        timestamp = now()
        with storage_stage(self.root, self.identity) as db, db.transaction() as connection:
            return connection.execute(
                "UPDATE ukb_deferred_pages SET status = 'resolved', updated_at = ? "
                "WHERE source_id = ? AND status = 'pending'",
                (timestamp, source_id),
            ).rowcount

    def clear_deferred_pages(
        self,
        source_id: str,
        *,
        page_paths: Sequence[str] | None = None,
    ) -> int:
        with storage_stage(self.root, self.identity) as db, db.transaction() as connection:
            if page_paths is None:
                return connection.execute(
                    "DELETE FROM ukb_deferred_pages WHERE source_id = ?",
                    (source_id,),
                ).rowcount
            deleted = 0
            for page_path in page_paths:
                deleted += connection.execute(
                    "DELETE FROM ukb_deferred_pages WHERE source_id = ? AND page_path = ?",
                    (source_id, page_path),
                ).rowcount
            return deleted

    def source_summary(self, source_id: str) -> dict[str, Any]:
        diagnostics = self.list_diagnostics(source_id)
        deferred = self.list_deferred_pages(source_id, status=None)
        counts = {
            ValidationSeverity.HARD_ERROR.value: 0,
            ValidationSeverity.AUTO_REPAIRED.value: 0,
            ValidationSeverity.SOFT_WARNING.value: 0,
            "deferred_pending": 0,
        }
        for record in diagnostics:
            counts[record.item.severity.value] += 1
        for page in deferred:
            if page.status == "pending":
                counts["deferred_pending"] += 1
        return {
            "source_id": source_id,
            "diagnostics": [record.to_dict() for record in diagnostics],
            "deferred_pages": [page.to_dict() for page in deferred],
            "counts": counts,
        }
