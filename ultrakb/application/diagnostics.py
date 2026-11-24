"""Shared read-only diagnostics summary, deferred page lookup, and retry preflight."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ultrakb.storage.database import open_database
from ultrakb.storage.diagnostics_store import DiagnosticsStore, StoredDiagnostic


@dataclass(frozen=True)
class SourceRetryPlan:
    """Resolved retry strategy for a source's deferred or explicitly selected pages."""

    source_id: str
    mode: Literal["refresh_pages", "retry_source"]
    page_paths: tuple[str, ...]
    deferred_matched: int


def read_source_diagnostics(kb_dir: Path, source_id: str) -> dict[str, Any]:
    """Read structured diagnostics and deferred pages via :class:`DiagnosticsStore`."""
    root = kb_dir.expanduser().resolve()
    try:
        with open_database(root, read_only=True) as db:
            identity = db.identity
        store = DiagnosticsStore(root, identity)
        summary = store.source_summary(source_id)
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
    root = kb_dir.expanduser().resolve()
    try:
        with open_database(root, read_only=True) as db:
            identity = db.identity
        store = DiagnosticsStore(root, identity)
        records = store.list_deferred_pages(source_id, status="pending")
        return tuple(record.page_path for record in records if record.page_path.strip())
    except Exception:
        return ()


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
) -> SourceRetryPlan:
    """Resolve whether a source retry targets specific/deferred pages or the full source."""
    explicit_pages = tuple(p.strip() for p in (page_paths or ()) if p and p.strip())
    deferred_matched = 0
    if explicit_pages:
        selected_pages = explicit_pages
    elif page_paths is None and not full_source:
        selected_pages = list_pending_deferred_pages(kb_dir, source_id)
        deferred_matched = len(selected_pages)
    else:
        selected_pages = ()

    mode: Literal["refresh_pages", "retry_source"] = (
        "refresh_pages" if selected_pages else "retry_source"
    )
    return SourceRetryPlan(
        source_id=source_id,
        mode=mode,
        page_paths=selected_pages,
        deferred_matched=deferred_matched,
    )


__all__ = [
    "SourceRetryPlan",
    "list_pending_deferred_pages",
    "list_stored_diagnostics",
    "plan_source_page_retry",
    "read_source_diagnostics",
]
