"""Tests for SQLite schema v40 -> v41 lossless migration and DiagnosticsStore."""

from __future__ import annotations

import json
import sqlite3

import pytest

from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.database import (
    CAPABILITIES,
    SCHEMA_VERSION,
    StorageFormatError,
    _preserve_wal,
    create_database,
    database_path,
    open_database,
)
from ultrakb.storage.diagnostics_store import DiagnosticsStore
from ultrakb.storage.upgrade import (
    PREDECESSOR_39_CAPABILITIES,
    PREDECESSOR_40_CAPABILITIES,
    PREDECESSOR_40_SCHEMA_DIGEST,
    schema_digest,
    upgrade_database,
)
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationSeverity,
)


def _downgrade_to_v40(root) -> None:
    connection = sqlite3.connect(database_path(root))
    _preserve_wal(connection)
    connection.execute("PRAGMA foreign_keys = OFF")
    for table in ("ukb_ingest_diagnostics", "ukb_deferred_pages"):
        connection.execute(f"DROP TABLE {table}")
    connection.execute(
        "UPDATE ukb_meta SET schema_version=40, minimum_writer_version=2, required_capabilities=?",
        (json.dumps(sorted(PREDECESSOR_40_CAPABILITIES)),),
    )
    connection.execute("UPDATE ukb_schema_versions SET version=40 WHERE component='ultrakb'")
    connection.commit()
    assert schema_digest(connection) == PREDECESSOR_40_SCHEMA_DIGEST
    connection.close()


def test_fresh_database_uses_schema_v41_with_diagnostics_capability(tmp_path):
    root = tmp_path / "kb"
    identity = create_database(root)
    assert SCHEMA_VERSION == 41
    assert "ingest-diagnostics-v1" in CAPABILITIES
    with open_database(root, expected=identity, read_only=True) as db:
        row = db.connection.execute(
            "SELECT schema_version, required_capabilities FROM ukb_meta WHERE singleton = 1"
        ).fetchone()
        assert row[0] == 41
        assert "ingest-diagnostics-v1" in json.loads(row[1])
        tables = {
            r[0]
            for r in db.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {"ukb_ingest_diagnostics", "ukb_deferred_pages"} <= tables


def test_v40_to_v41_upgrade_is_atomic_lossless_and_idempotent(tmp_path):
    root = tmp_path / "kb"
    identity = create_database(root)
    catalog = CatalogStore(root, identity)
    doc = tmp_path / "report.md"
    doc.write_text("# Report\n\nExisting data survives migration.", encoding="utf-8")
    revision = catalog.admit(doc, source_key="report")

    _downgrade_to_v40(root)

    # Read-only open works on v40 predecessor; read-write open refuses until explicit upgrade
    assert catalog.read_original(revision.revision_id) == doc.read_bytes()
    with pytest.raises(StorageFormatError):
        with open_database(root):
            pass

    # Explicit atomic upgrade to v41
    assert upgrade_database(root) == identity
    # Idempotent when already at v41
    assert upgrade_database(root) == identity
    # Existing data is preserved intact
    assert catalog.revision(revision.revision_id) == revision
    assert catalog.read_original(revision.revision_id) == doc.read_bytes()

    # Post-upgrade write open & DiagnosticsStore work cleanly
    store = DiagnosticsStore(root, identity)
    diag = DiagnosticItem(
        code="ghost_wikilinks_stripped",
        severity=ValidationSeverity.AUTO_REPAIRED,
        stage=PipelineStage.COMPILING_PAGES.value,
        message="自动剥离 2 个无效双链",
        target_path="concepts/example.md",
        repair_action="stripped_brackets",
        recoverable=False,
        suggested_action=SuggestedAction.NONE.value,
    )
    stored = store.record_diagnostic(
        revision.source_id, diag, source_revision_id=revision.revision_id
    )
    assert stored.item == diag
    assert len(store.list_diagnostics(revision.source_id)) == 1


def test_v39_to_v41_direct_upgrade_preserves_sources(tmp_path):
    root = tmp_path / "kb"
    identity = create_database(root)
    catalog = CatalogStore(root, identity)
    doc = tmp_path / "legacy.md"
    doc.write_text("# Legacy\n\nv39 content.", encoding="utf-8")
    revision = catalog.admit(doc, source_key="legacy")

    connection = sqlite3.connect(database_path(root))
    _preserve_wal(connection)
    connection.execute("PRAGMA foreign_keys = OFF")
    drop_tables = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND "
        "(name LIKE 'ukb_recognition_%' OR name IN "
        "('ukb_processing_recognition','ukb_user_rounds','ukb_ingest_diagnostics','ukb_deferred_pages'))"
    ).fetchall()
    for (name,) in drop_tables:
        connection.execute(f"DROP TABLE {name}")
    connection.execute(
        "UPDATE ukb_meta SET schema_version=39, minimum_writer_version=1, required_capabilities=?",
        (json.dumps(sorted(PREDECESSOR_39_CAPABILITIES)),),
    )
    connection.execute("UPDATE ukb_schema_versions SET version=39 WHERE component='ultrakb'")
    connection.commit()
    connection.close()

    assert upgrade_database(root) == identity
    assert catalog.revision(revision.revision_id) == revision
    with open_database(root, expected=identity) as db:
        assert (
            db.connection.execute(
                "SELECT schema_version FROM ukb_meta WHERE singleton=1"
            ).fetchone()[0]
            == 41
        )


def test_diagnostics_store_crud_and_deferred_pages_lifecycle(tmp_path):
    root = tmp_path / "kb"
    identity = create_database(root)
    catalog = CatalogStore(root, identity)
    doc = tmp_path / "guide.md"
    doc.write_text("# Guide\n\nContent.", encoding="utf-8")
    revision = catalog.admit(doc, source_key="guide")

    store = DiagnosticsStore(root, identity)
    d1 = DiagnosticItem(
        code="plan_entity_type_fallback",
        severity=ValidationSeverity.AUTO_REPAIRED,
        stage=PipelineStage.COMPILING_PAGES.value,
        message="未知实体类型回退为 other",
        target_path="entities/tool.md",
        repair_action="entity_type_to_other",
    )
    d2 = DiagnosticItem(
        code="page_deferred",
        severity=ValidationSeverity.SOFT_WARNING,
        stage=PipelineStage.COMPILING_PAGES.value,
        message="单页生成失败已延后",
        target_path="concepts/hard-topic.md",
        recoverable=True,
        suggested_action=SuggestedAction.RETRY_PAGE.value,
    )
    written = store.record_diagnostics(
        revision.source_id, (d1, d2), source_revision_id=revision.revision_id
    )
    assert len(written) == 2
    assert len(store.list_diagnostics(revision.source_id)) == 2
    assert (
        len(store.list_diagnostics(revision.source_id, severity=ValidationSeverity.SOFT_WARNING))
        == 1
    )

    first_def = store.record_deferred_page(
        revision.source_id,
        "concepts/hard-topic.md",
        reason_code="page_deferred",
        reason_message="首次失败",
    )
    assert first_def.attempts == 1 and first_def.status == "pending"

    # Re-recording increments attempts and refreshes reason
    second_def = store.record_deferred_page(
        revision.source_id,
        "concepts/hard-topic.md",
        reason_code="page_deferred",
        reason_message="二次失败",
    )
    assert second_def.attempts == 2 and second_def.reason_message == "二次失败"

    summary = store.source_summary(revision.source_id)
    assert summary["counts"] == {
        "hard_error": 0,
        "auto_repaired": 1,
        "soft_warning": 1,
        "deferred_pending": 1,
    }

    assert store.resolve_deferred_page(revision.source_id, "concepts/hard-topic.md") is True
    assert store.list_deferred_pages(revision.source_id, status="pending") == ()
    assert len(store.list_deferred_pages(revision.source_id, status="resolved")) == 1

    assert store.clear_deferred_pages(revision.source_id) == 1
    assert store.clear_diagnostics(revision.source_id) == 2
    assert store.list_diagnostics(revision.source_id) == ()
