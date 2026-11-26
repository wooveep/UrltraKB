"""Tests for lossless predecessor upgrades and DiagnosticsStore."""

from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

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
from ultrakb.storage.diagnostics_schema import (
    DEFERRED_UNIT_INDEX,
    LEGACY_DEFERRED_PAGES_SCHEMA,
)
from ultrakb.storage.diagnostics_store import DiagnosticsStore
from ultrakb.storage.upgrade import (
    PREDECESSOR_SCHEMAS,
    PREDECESSOR_UNIT_42_CAPABILITIES,
    PREDECESSOR_UNIT_42_SCHEMA_DIGEST,
    schema_digest,
    upgrade_database,
)
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationSeverity,
)


def _downgrade(root, schema: int, *, unit_pages: bool = False) -> None:
    writer, capabilities, digest = PREDECESSOR_SCHEMAS[schema]
    if unit_pages:
        assert schema == 42
        capabilities, digest = PREDECESSOR_UNIT_42_CAPABILITIES, PREDECESSOR_UNIT_42_SCHEMA_DIGEST
    with closing(sqlite3.connect(database_path(root))) as connection, connection:
        _preserve_wal(connection)
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("DROP TABLE ukb_artifact_epoch_groups")
        if schema < 42:
            connection.execute("DROP TABLE ukb_deferred_retry_intents")
        if schema <= 40:
            connection.execute("DROP TABLE ukb_ingest_diagnostics")
            connection.execute("DROP TABLE ukb_deferred_pages")
        elif not unit_pages:
            connection.execute("ALTER TABLE ukb_deferred_pages RENAME TO current_ledger")
            table, index = LEGACY_DEFERRED_PAGES_SCHEMA
            connection.execute(table)
            connection.execute("INSERT INTO ukb_deferred_pages SELECT * FROM current_ledger")
            connection.execute("DROP TABLE current_ledger")
            connection.execute(index)
            if schema == 42:
                connection.execute(DEFERRED_UNIT_INDEX)
        if schema == 39:
            tables = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND "
                "(name LIKE 'ukb_recognition_%' OR name IN "
                "('ukb_processing_recognition','ukb_user_rounds'))"
            ).fetchall()
            for (name,) in tables:
                connection.execute(f"DROP TABLE {name}")
        connection.execute(
            "UPDATE ukb_meta SET schema_version=?, minimum_writer_version=?, "
            "required_capabilities=?",
            (schema, writer, json.dumps(sorted(capabilities))),
        )
        connection.execute(
            "UPDATE ukb_schema_versions SET version=? WHERE component='ultrakb'", (schema,)
        )
        assert schema_digest(connection) == digest


def test_fresh_database_has_diagnostics_and_deferred_retry_capabilities(tmp_path):
    root = tmp_path / "kb"
    identity = create_database(root)
    assert "ingest-diagnostics-v1" in CAPABILITIES
    with open_database(root, expected=identity, read_only=True) as db:
        row = db.connection.execute(
            "SELECT schema_version, required_capabilities FROM ukb_meta WHERE singleton = 1"
        ).fetchone()
        assert row[0] == SCHEMA_VERSION
        assert "ingest-diagnostics-v1" in json.loads(row[1])
        tables = {
            r[0]
            for r in db.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert "deferred-retry-intents-v1" in json.loads(row[1])
        assert {
            "ukb_ingest_diagnostics",
            "ukb_deferred_pages",
            "ukb_deferred_retry_intents",
        } <= tables


def test_v40_upgrade_is_atomic_lossless_and_idempotent(tmp_path):
    root = tmp_path / "kb"
    identity = create_database(root)
    catalog = CatalogStore(root, identity)
    doc = tmp_path / "report.md"
    doc.write_text("# Report\n\nExisting data survives migration.", encoding="utf-8")
    revision = catalog.admit(doc, source_key="report")

    _downgrade(root, 40)

    # Read-only open works on v40 predecessor; read-write open refuses until explicit upgrade
    assert catalog.read_original(revision.revision_id) == doc.read_bytes()
    with pytest.raises(StorageFormatError):
        with open_database(root):
            pass

    # Explicit atomic upgrade to the current schema.
    assert upgrade_database(root) == identity
    # Idempotent when already upgraded.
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


def test_v39_direct_upgrade_preserves_sources(tmp_path):
    root = tmp_path / "kb"
    identity = create_database(root)
    catalog = CatalogStore(root, identity)
    doc = tmp_path / "legacy.md"
    doc.write_text("# Legacy\n\nv39 content.", encoding="utf-8")
    revision = catalog.admit(doc, source_key="legacy")

    _downgrade(root, 39)

    assert upgrade_database(root) == identity
    assert catalog.revision(revision.revision_id) == revision
    with open_database(root, expected=identity) as db:
        assert (
            db.connection.execute(
                "SELECT schema_version FROM ukb_meta WHERE singleton=1"
            ).fetchone()[0]
            == SCHEMA_VERSION
        )


@pytest.mark.parametrize("schema", (41, 42))
def test_upgrade_preserves_existing_deferred_pages(tmp_path, schema):
    root = tmp_path / "kb"
    identity = create_database(root)
    source = tmp_path / "notes.md"
    source.write_text("# Notes\n", encoding="utf-8")
    revision = CatalogStore(root, identity).admit(source, source_key="notes")
    diagnostics = DiagnosticsStore(root, identity)
    record = diagnostics.record_deferred_page(revision.source_id, "concepts/notes.md")
    _downgrade(root, schema)

    with pytest.raises(StorageFormatError):
        with open_database(root):
            pass
    assert upgrade_database(root) == identity
    assert diagnostics.list_deferred_pages(revision.source_id) == (record,)


@pytest.mark.integration
@pytest.mark.parametrize("schema", (39, 40, 41, 42))
@pytest.mark.parametrize("by_folder", (False, True))
def test_desktop_open_migrates_only_the_selected_kb(tmp_path, monkeypatch, schema, by_folder):
    from fastapi.testclient import TestClient

    from ultrakb.application.knowledge_bases import initialize_kb
    from ultrakb.config import resolve_kb_alias
    from ultrakb.daemon import build_sidecar_app

    kb_root = tmp_path / "libraries"
    monkeypatch.setenv("ULTRAKB_KB_ROOT", str(kb_root))
    other = kb_root / "unopened"
    root = tmp_path / "external" if by_folder else kb_root / "selected"
    for kb in (root, other):
        initialize_kb(kb, seed_environment=False)
    with open_database(root, read_only=True) as db:
        identity = db.identity
    doc = tmp_path / "original.md"
    doc.write_text("# Original\n\nKeep this text.", encoding="utf-8")
    catalog = CatalogStore(root, identity)
    revision = catalog.admit(doc, source_key="original")
    _downgrade(root, schema)
    _downgrade(other, 41)

    token = "test-workspace-migration-token"
    headers = {"Authorization": f"Bearer {token}"}
    app = build_sidecar_app(task_history_dir=tmp_path / "tasks", api_token=token)
    with TestClient(app) as client:
        assert client.get("/api/v1/kbs", headers=headers).status_code == 200
        with open_database(root, read_only=True) as db:
            assert db.schema_version == schema
        if by_folder:
            response = client.post(
                "/api/v1/init",
                headers=headers,
                json={"kb": "selected", "path": str(root), "open_existing": True},
            )
            assert response.status_code == 200, response.text
            assert response.json()["created"] is False
            assert resolve_kb_alias("selected") == root
        else:
            response = client.post(
                "/api/v1/kb/open",
                headers=headers,
                json={"kb": "selected", "expected_path": str(root)},
            )
            assert response.status_code == 200, response.text
            assert response.json()["schema_version"] == SCHEMA_VERSION
        assert response.json()["upgraded_from"] == schema

        reopened = client.post("/api/v1/kb/open", headers=headers, json={"kb": "selected"})
        assert reopened.status_code == 200, reopened.text
        assert reopened.json()["upgraded_from"] is None

    with open_database(root, expected=identity) as db:
        assert db.schema_version == SCHEMA_VERSION
    assert catalog.read_original(revision.revision_id) == doc.read_bytes()
    with open_database(other, read_only=True) as db:
        assert db.schema_version == 41


def test_desktop_open_uses_listed_path_when_alias_collides(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from ultrakb.api import create_app
    from ultrakb.application.knowledge_bases import initialize_kb
    from ultrakb.config import register_kb_alias

    root = tmp_path / "libraries"
    listed, external = root / "selected", tmp_path / "external"
    monkeypatch.setenv("ULTRAKB_KB_ROOT", str(root))
    monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
    for kb in (listed, external):
        initialize_kb(kb, seed_environment=False)
        _downgrade(kb, 41)
    register_kb_alias("selected", external)
    with TestClient(create_app()) as client:
        [item] = [
            entry
            for entry in client.get("/api/v1/kbs").json()["knowledge_bases"]
            if entry["name"] == "selected"
        ]
        assert item["path"] == str(listed)
        stale = client.post(
            "/api/v1/kb/open",
            json={"kb": "selected", "expected_path": str(external)},
        )
        assert stale.status_code == 409
        opened = client.post(
            "/api/v1/kb/open",
            json={"kb": item["name"], "expected_path": item["path"]},
        )
        assert opened.json()["upgraded_from"] == 41
    with open_database(listed) as db:
        assert not db.needs_upgrade
    with open_database(external, read_only=True) as db:
        assert db.schema_version == 41


def test_desktop_open_checks_the_listed_identity_at_the_same_path(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from ultrakb.api import create_app
    from ultrakb.application.knowledge_bases import initialize_kb
    from ultrakb.kb_admin import delete_kb

    monkeypatch.setenv("ULTRAKB_KB_ROOT", str(tmp_path))
    monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
    root = tmp_path / "selected"
    initialize_kb(root, seed_environment=False)
    _downgrade(root, 41)
    with TestClient(create_app()) as client:
        [card] = client.get("/api/v1/kbs").json()["knowledge_bases"]
        delete_kb(root)
        initialize_kb(root, seed_environment=False)
        _downgrade(root, 40)
        selection = {"kb": card["name"], "expected_path": card["path"]}
        for identity in (card["storage_identity"], None):
            stale = client.post(
                "/api/v1/kb/open", json={**selection, "expected_storage_identity": identity}
            )
            assert stale.status_code == 409, stale.text
        with open_database(root, read_only=True) as db:
            assert db.schema_version == 40 and db.needs_upgrade
        [fresh] = client.get("/api/v1/kbs").json()["knowledge_bases"]
        assert fresh["storage_identity"] != card["storage_identity"]
        opened = client.post(
            "/api/v1/kb/open",
            json={**selection, "expected_storage_identity": fresh["storage_identity"]},
        )
        assert opened.status_code == 200 and opened.json()["upgraded_from"] == 40


def test_cli_upgrade_refuses_missing_wal_and_preserves_committed_pages(tmp_path):
    from click.testing import CliRunner

    from ultrakb.application.knowledge_bases import initialize_kb
    from ultrakb.cli import cli

    root = tmp_path / "kb"
    initialize_kb(root, seed_environment=False)
    original = tmp_path / "notes.md"
    original.write_text("# Notes", encoding="utf-8")
    with open_database(root, read_only=True) as db:
        identity = db.identity
    source = CatalogStore(root, identity).admit(original, source_key="notes")
    _downgrade(root, 41)
    db_path = database_path(root)
    page = "concepts/notes.md"
    with closing(sqlite3.connect(db_path)) as connection:
        _preserve_wal(connection)
        assert connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
        with connection:
            connection.execute(
                "INSERT INTO ukb_deferred_pages (source_id, page_path, reason_code, "
                "reason_message, created_at, updated_at) "
                "VALUES (?, ?, 'test', 'required', '0', '0')",
                (source.source_id, page),
            )
    wal = db_path.with_name(db_path.name + "-wal")
    saved_wal = wal.rename(tmp_path / "original-wal")
    unchanged = db_path.read_bytes()
    command = ["--kb-dir", str(root), "storage", "upgrade"]
    failed = CliRunner().invoke(cli, command)
    assert failed.exit_code != 0 and "WAL" in failed.output
    assert db_path.read_bytes() == unchanged and not wal.exists()
    saved_wal.rename(wal)
    upgraded = CliRunner().invoke(cli, command)
    assert upgraded.exit_code == 0, upgraded.output
    assert [row.page_path for row in DiagnosticsStore(root, identity).list_deferred_pages()] == [
        page
    ]


def test_unregistered_predecessor_can_be_diagnosed_recovered_and_opened_by_path(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from ultrakb.api import create_app
    from ultrakb.application.knowledge_bases import initialize_kb
    from ultrakb.kb_admin import unregister_kb

    monkeypatch.setenv("ULTRAKB_KB_ROOT", str(tmp_path / "libraries"))
    monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
    root = tmp_path / "external"
    initialize_kb(root, seed_environment=False)
    unregister_kb(root)
    _downgrade(root, 41)
    db_path = database_path(root)
    db_path.with_name(db_path.name + "-shm").unlink()
    target = {"path": str(root)}
    with TestClient(create_app()) as client:
        assert client.get("/api/v1/kbs").json()["knowledge_bases"] == []
        selection = {**target, "kb": "meeting-notes", "open_existing": True}
        assert client.post("/api/v1/init", json=selection).status_code != 200
        report = client.post("/api/v1/admin/kb/diagnose", json=target)
        assert report.status_code == 200 and report.json()["recoverable_wal_shm"]
        recovery = client.post(
            "/api/v1/admin/kb/recover", json={**target, "rebuild_wal_shm": True, "run_repair": True}
        )
        assert recovery.status_code == 200 and recovery.json()["recovered"], recovery.text
        with open_database(root, read_only=True) as db:
            assert db.schema_version == 41 and db.needs_upgrade
        opened = client.post("/api/v1/init", json=selection)
        assert opened.status_code == 200 and opened.json()["upgraded_from"] == 41, opened.text
        [workspace] = client.get("/api/v1/kbs").json()["knowledge_bases"]
        assert workspace["name"] == "meeting-notes" and workspace["path"] == str(root)


def test_concurrent_workspace_opens_migrate_once(tmp_path, monkeypatch):
    from ultrakb.application.knowledge_bases import initialize_kb, open_workspace
    from ultrakb.storage import upgrade

    root = tmp_path / "kb"
    initialize_kb(root, seed_environment=False)
    _downgrade(root, 41)
    both_ready = Barrier(2, timeout=10)
    migrate = upgrade.migrate_database

    def simultaneous_migration(root, **options):
        both_ready.wait()
        return migrate(root, **options)

    monkeypatch.setattr(upgrade, "migrate_database", simultaneous_migration)
    with ThreadPoolExecutor(max_workers=2) as threads:
        first = threads.submit(open_workspace, root)
        second = threads.submit(open_workspace, root)
        assert {first.result(timeout=10), second.result(timeout=10)} == {41, None}
    assert open_workspace(root) is None


@pytest.mark.parametrize("replace_directory", (False, True))
def test_workspace_open_does_not_upgrade_a_replacement_kb(tmp_path, monkeypatch, replace_directory):
    from ultrakb.application.knowledge_bases import initialize_kb, open_workspace
    from ultrakb.lifecycle import KnowledgeBaseRemoved
    from ultrakb.storage import upgrade

    root, replacement, saved = (tmp_path / name for name in ("kb", "replacement", "saved"))
    for kb in (root, replacement):
        initialize_kb(kb, seed_environment=False)
    _downgrade(root, 41)
    _downgrade(replacement, 40)
    migrate = upgrade.migrate_database

    def replace_then_migrate(root, **options):
        if replace_directory:
            root.rename(saved)
            replacement.rename(root)
        else:
            (root / ".ultrakb").rename(saved)
            (replacement / ".ultrakb").rename(root / ".ultrakb")
        return migrate(root, **options)

    monkeypatch.setattr(upgrade, "migrate_database", replace_then_migrate)
    expected = KnowledgeBaseRemoved if replace_directory else StorageFormatError
    with pytest.raises(expected):
        open_workspace(root)
    with open_database(root, read_only=True) as db:
        assert db.schema_version == 40


@pytest.mark.integration
def test_failed_desktop_migration_rolls_back_and_can_be_retried(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from ultrakb.application.knowledge_bases import initialize_kb
    from ultrakb.daemon import build_sidecar_app
    from ultrakb.storage import upgrade

    monkeypatch.setenv("ULTRAKB_KB_ROOT", str(tmp_path))
    root = tmp_path / "kb"
    initialize_kb(root, seed_environment=False)
    _downgrade(root, 41)
    token = "test-workspace-migration-retry-token"
    headers = {"Authorization": f"Bearer {token}"}
    app = build_sidecar_app(task_history_dir=tmp_path / "tasks", api_token=token)
    with TestClient(app) as client:
        with monkeypatch.context() as fault:
            fault.setattr(
                upgrade,
                "DEFERRED_RETRY_SCHEMA",
                (*upgrade.DEFERRED_RETRY_SCHEMA, "INSERT INTO unavailable_table VALUES (1)"),
            )
            failed = client.post("/api/v1/kb/open", headers=headers, json={"kb": "kb"})
        assert failed.status_code == 409, failed.text
        assert "upgrade failed" in failed.json()["detail"]
        with open_database(root, read_only=True) as db:
            assert db.schema_version == 41
            assert schema_digest(db.connection) == PREDECESSOR_SCHEMAS[41][2]
        retried = client.post("/api/v1/kb/open", headers=headers, json={"kb": "kb"})
        assert retried.status_code == 200, retried.text
        assert retried.json()["upgraded_from"] == 41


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
