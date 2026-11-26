"""Persistent ingest diagnostics and deferred derived-page ledger."""

from __future__ import annotations

_INGEST_DIAGNOSTICS = (
    """CREATE TABLE ukb_ingest_diagnostics (
        diagnostic_id TEXT PRIMARY KEY,
        source_id TEXT NOT NULL REFERENCES ukb_sources(source_id),
        source_revision_id TEXT REFERENCES ukb_source_revisions(revision_id),
        unit_id TEXT REFERENCES ukb_import_units(unit_id),
        unit_revision_id TEXT REFERENCES ukb_unit_revisions(unit_revision_id),
        execution_id TEXT REFERENCES ukb_executions(execution_id),
        code TEXT NOT NULL,
        severity TEXT NOT NULL CHECK (severity IN ('hard_error', 'auto_repaired', 'soft_warning')),
        stage TEXT NOT NULL CHECK (stage IN
            ('acquiring', 'parsing', 'indexing', 'compiling_summary',
             'compiling_pages', 'publishing')),
        message TEXT NOT NULL,
        target_path TEXT,
        repair_action TEXT,
        recoverable INTEGER NOT NULL DEFAULT 0 CHECK (recoverable IN (0, 1)),
        suggested_action TEXT NOT NULL DEFAULT 'none' CHECK (suggested_action IN
            ('none', 'retry_page', 'retry_item', 'configure_parser', 'configure_capacity')),
        created_at TEXT NOT NULL
    )""",
    "CREATE INDEX ukb_ingest_diagnostics_source "
    "ON ukb_ingest_diagnostics(source_id, created_at DESC, diagnostic_id)",
    "CREATE INDEX ukb_ingest_diagnostics_unit "
    "ON ukb_ingest_diagnostics(unit_revision_id, created_at DESC)",
)

_DEFERRED_PAGES_TABLE = """CREATE TABLE ukb_deferred_pages (
        source_id TEXT NOT NULL REFERENCES ukb_sources(source_id),
        page_path TEXT NOT NULL,
        unit_id TEXT REFERENCES ukb_import_units(unit_id),
        unit_revision_id TEXT REFERENCES ukb_unit_revisions(unit_revision_id),
        reason_code TEXT NOT NULL,
        reason_message TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending' CHECK (
            status IN ('pending', 'resolved', 'dismissed')
        ),
        attempts INTEGER NOT NULL DEFAULT 1 CHECK (attempts >= 1),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL{key}
    )"""
_DEFERRED_STATUS_INDEX = (
    "CREATE INDEX ukb_deferred_pages_status ON ukb_deferred_pages(status, source_id, page_path)"
)
DEFERRED_UNIT_INDEX = (
    "CREATE INDEX ukb_deferred_pages_unit ON ukb_deferred_pages(source_id, unit_id, status)"
)
DEFERRED_PAGE_KEY = "source_id, page_path, COALESCE(unit_id, '')"

LEGACY_DEFERRED_PAGES_SCHEMA = (
    _DEFERRED_PAGES_TABLE.format(key=",\n        PRIMARY KEY (source_id, page_path)"),
    _DEFERRED_STATUS_INDEX,
)
LEGACY_DIAGNOSTICS_SCHEMA = _INGEST_DIAGNOSTICS + LEGACY_DEFERRED_PAGES_SCHEMA

_UNIT_PAGE_TABLE = _DEFERRED_PAGES_TABLE.format(key="")
_UNIT_PAGE_INDEXES = (
    _DEFERRED_STATUS_INDEX,
    f"CREATE UNIQUE INDEX ukb_deferred_pages_key ON ukb_deferred_pages({DEFERRED_PAGE_KEY})",
    DEFERRED_UNIT_INDEX,
)
DIAGNOSTICS_SCHEMA = _INGEST_DIAGNOSTICS + (_UNIT_PAGE_TABLE,) + _UNIT_PAGE_INDEXES

# Rebuild only the ledger whose unique key previously excluded the processing unit.
DEFERRED_PAGE_IDENTITY_UPGRADE = (
    "ALTER TABLE ukb_deferred_pages RENAME TO ukb_deferred_pages_legacy",
    _UNIT_PAGE_TABLE,
    "INSERT INTO ukb_deferred_pages SELECT * FROM ukb_deferred_pages_legacy",
    "DROP TABLE ukb_deferred_pages_legacy",
    *_UNIT_PAGE_INDEXES,
)
