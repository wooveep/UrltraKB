"""Shared read-only diagnostics summary, deferred page lookup, and retry preflight."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.database import open_database
from ultrakb.storage.diagnostics_store import DeferredPageRecord, DiagnosticsStore, StoredDiagnostic


@dataclass(frozen=True)
class SourceRetryPlan:
    """Resolved retry strategy for a source's deferred or explicitly selected pages."""

    source_id: str
    mode: Literal["retry_deferred_pages", "refresh_pages", "retry_source"]
    page_paths: tuple[str, ...]
    deferred_matched: int
    source_revision_id: str | None = None
    deferred_unit_revisions: tuple[tuple[str, str | None], ...] = ()


def read_source_diagnostics(kb_dir: Path, source_id: str) -> dict[str, Any]:
    """Read structured diagnostics and deferred pages via :class:`DiagnosticsStore`."""
    root = kb_dir.expanduser().resolve()
    try:
        with open_database(root, read_only=True) as db:
            identity = db.identity
        store = DiagnosticsStore(root, identity)
        summary = store.source_summary(source_id)
        from .recognition_diagnostics import current_vlm_recovery

        try:
            summary.update(current_vlm_recovery(root, identity, source_id))
        except (KeyError, OSError, ValueError, RuntimeError):
            # Diagnostic rows remain usable even if a recognition round is not visible.
            pass
        return {
            **summary,
            "storage_available": True,
        }
    except Exception:
        pass

    db_path = root / ".ultrakb" / "kb.sqlite"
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


def list_pending_deferred_pages(kb_dir: Path, source_id: str) -> tuple[str, ...]:
    """Return pending deferred derived page paths for ``source_id``."""
    return tuple(
        dict.fromkeys(
            row.page_path for row in _deferred_records(kb_dir, source_id, status="pending")
        )
    )


def _deferred_records(
    kb_dir: Path, source_id: str, *, status: str | None
) -> tuple[DeferredPageRecord, ...]:
    root = kb_dir.expanduser().resolve()
    try:
        with open_database(root, read_only=True) as db:
            identity = db.identity
        store = DiagnosticsStore(root, identity)
        records = store.list_deferred_pages(source_id, status=status, current_only=True)
        return tuple(
            record
            for record in records
            if record.status in {"pending", "resolved"} and record.page_path.strip()
        )
    except Exception:
        return ()


def deferred_page_candidates(
    records: Iterable[DeferredPageRecord],
) -> dict[str, list[DeferredPageRecord]]:
    """Group pages without losing independent unit revisions for the same path."""
    by_path: dict[str, list[DeferredPageRecord]] = {}
    for record in records:
        if record.status in {"pending", "resolved"}:
            by_path.setdefault(record.page_path, []).append(record)
    for path, rows in by_path.items():
        bound = [row for row in rows if row.unit_revision_id is not None] or rows
        by_path[path] = [row for row in bound if row.status == "pending"] or bound
    return by_path


def list_stored_diagnostics(
    kb_dir: Path,
    *,
    source_id: str | None = None,
    execution_id: str | None = None,
    limit: int = 500,
) -> tuple[StoredDiagnostic, ...]:
    """Read persisted :class:`StoredDiagnostic` records filtered by source or execution."""
    root = kb_dir.expanduser().resolve()
    try:
        with open_database(root, read_only=True) as db:
            identity = db.identity
        store = DiagnosticsStore(root, identity)
        records = store.list_diagnostics(source_id, limit=limit)
    except Exception:
        return ()
    if execution_id is not None:
        return tuple(record for record in records if record.execution_id == execution_id)
    return records


def plan_source_page_retry(
    kb_dir: Path,
    source_id: str,
    *,
    page_paths: Sequence[str] | None = None,
    full_source: bool = False,
    unit_revision_id: str | None = None,
    deferred_only: bool = False,
) -> SourceRetryPlan:
    """Resolve whether a source retry targets specific/deferred pages or the full source."""
    explicit_pages = tuple(p.strip() for p in (page_paths or ()) if p and p.strip())
    if full_source and explicit_pages:
        raise ValueError("Select either a full-source retry or individual pages")
    if deferred_only and (full_source or not explicit_pages):
        raise ValueError("Select explicit deferred pages to retry")
    if unit_revision_id is not None and (full_source or not explicit_pages):
        raise ValueError("A processing revision requires explicit deferred pages")
    deferred: dict[str, list[DeferredPageRecord]] = {}
    if not full_source:
        # An explicit retry of a recently resolved row is still a deferred-page request.
        records = _deferred_records(kb_dir, source_id, status=None if explicit_pages else "pending")
        deferred = deferred_page_candidates(
            row
            for row in records
            if unit_revision_id is None or row.unit_revision_id == unit_revision_id
        )
    selected_pages = explicit_pages or (tuple(deferred) if page_paths is None else ())
    deferred_matched = len(set(selected_pages).intersection(deferred))
    if (unit_revision_id is not None or deferred_only) and deferred_matched != len(selected_pages):
        raise ValueError("所选待补页的处理版本已变化，请重新查看诊断。")
    if deferred_matched and deferred_matched != len(selected_pages):
        raise ValueError("Select only distinct deferred pages for one retry")
    mode: Literal["retry_deferred_pages", "refresh_pages", "retry_source"]
    source_revision_id = None
    if deferred_matched:
        mode = "retry_deferred_pages"
        with open_database(kb_dir, read_only=True) as db:
            identity = db.identity
        source_revision_id = CatalogStore(kb_dir, identity).source(source_id).revision_id
    else:
        mode = "refresh_pages" if selected_pages else "retry_source"
    return SourceRetryPlan(
        source_id=source_id,
        mode=mode,
        page_paths=selected_pages,
        deferred_matched=deferred_matched,
        source_revision_id=source_revision_id,
        deferred_unit_revisions=(
            tuple((path, row.unit_revision_id) for path in selected_pages for row in deferred[path])
            if deferred_matched
            else ()
        ),
    )


__all__ = [
    "SourceRetryPlan",
    "list_pending_deferred_pages",
    "list_stored_diagnostics",
    "plan_source_page_retry",
    "read_source_diagnostics",
]
