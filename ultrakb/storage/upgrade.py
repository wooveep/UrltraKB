"""Explicit, atomic v2 predecessor upgrades. Normal opening never migrates."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from ultrakb.lifecycle import exclusive_lifecycle, expected_generation

from .artifact_schema import ARTIFACT_EPOCH_GROUPS, LEGACY_DOCUMENT_GROUPS
from .database import (
    CAPABILITIES,
    SCHEMA_VERSION,
    WRITER_VERSION,
    DatabaseIdentity,
    StorageFormatError,
    _preserve_wal,
    _validate,
    database_path,
    open_database,
    require_sqlite,
)
from .deferred_retry_intents import DEFERRED_RETRY_SCHEMA
from .diagnostics_schema import DEFERRED_PAGE_IDENTITY_UPGRADE, LEGACY_DIAGNOSTICS_SCHEMA
from .recognition_schema import RECOGNITION_SCHEMA

PREDECESSOR_39_CAPABILITIES = frozenset({"cas-v1", "independent-commits-v1", "condb-tree-scope-v2"})
# Frozen before any recognition DDL; normalized sqlite_master has 224 objects.
PREDECESSOR_39_SCHEMA_DIGEST = "da3812ec7afa59cd6044c81d41d17ff6535f8b6aef2c1f8ec77469f3a58b89c6"

PREDECESSOR_40_CAPABILITIES = frozenset(
    {"cas-v1", "independent-commits-v1", "condb-tree-scope-v2", "pdf-recognition-v1"}
)
# Frozen at v40 (before ingest-diagnostics-v1 DDL).
PREDECESSOR_40_SCHEMA_DIGEST = "d54a1d3ecf89fa4b666e7cb6d5349a9f704b65130f5ba2421989a6e89c655dfb"

PREDECESSOR_41_CAPABILITIES = PREDECESSOR_40_CAPABILITIES | {"ingest-diagnostics-v1"}
PREDECESSOR_41_SCHEMA_DIGEST = "34b4d57ef7daf9879224fa42034ebf6bbc9bd47f06465e8a5900d0d90864dca4"

PREDECESSOR_42_CAPABILITIES = PREDECESSOR_41_CAPABILITIES | {"deferred-retry-intents-v1"}
PREDECESSOR_42_SCHEMA_DIGEST = "ab90b4e476cc1b5b216d4b276caff12fcffcf8cb61c7dd7366a9d1d106d08965"
PREDECESSOR_UNIT_42_CAPABILITIES = PREDECESSOR_42_CAPABILITIES | {"unit-deferred-pages-v1"}
PREDECESSOR_UNIT_42_SCHEMA_DIGEST = (
    "ec00299cb5bf0ae0f4add30799f12d6b5e96d053da1a42ee47afae94df632113"
)

PREDECESSOR_CAPABILITIES = PREDECESSOR_41_CAPABILITIES
PREDECESSOR_SCHEMA_DIGEST = PREDECESSOR_41_SCHEMA_DIGEST

PREDECESSOR_SCHEMAS: dict[int, tuple[int, frozenset[str], str]] = {
    39: (1, PREDECESSOR_39_CAPABILITIES, PREDECESSOR_39_SCHEMA_DIGEST),
    40: (2, PREDECESSOR_40_CAPABILITIES, PREDECESSOR_40_SCHEMA_DIGEST),
    41: (2, PREDECESSOR_41_CAPABILITIES, PREDECESSOR_41_SCHEMA_DIGEST),
    42: (2, PREDECESSOR_42_CAPABILITIES, PREDECESSOR_42_SCHEMA_DIGEST),
}


def predecessor_schema(schema: int, capabilities: frozenset[str]):
    if schema == 42 and capabilities == PREDECESSOR_UNIT_42_CAPABILITIES:
        return (2, PREDECESSOR_UNIT_42_CAPABILITIES, PREDECESSOR_UNIT_42_SCHEMA_DIGEST)
    return PREDECESSOR_SCHEMAS.get(schema)


def schema_digest(connection: sqlite3.Connection) -> str:
    rows = [
        (kind, name, table, re.sub(r"\s+", " ", sql).strip())
        for kind, name, table, sql in connection.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE sql IS NOT NULL "
            "AND name NOT LIKE 'sqlite_%' ORDER BY type,name"
        )
    ]
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class DatabaseMigration:
    identity: DatabaseIdentity
    upgraded_from: int | None


def upgrade_database(root: Path) -> DatabaseIdentity:
    """Explicitly migrate the database and return its preserved identity."""
    return migrate_database(root).identity


def migrate_database(
    root: Path, *, expected: DatabaseIdentity | None = None, generation: str | None = None
) -> DatabaseMigration:
    """Validate the predecessor under the exclusive lifecycle and commit all DDL atomically."""
    require_sqlite()
    with exclusive_lifecycle(root), expected_generation(root, generation):
        # Every caller must validate the intact active WAL before opening a writer.
        with open_database(root, expected=expected, read_only=True) as db:
            if not db.needs_upgrade:
                return DatabaseMigration(db.identity, None)
            validated_identity = db.identity
        path = database_path(root)
        if not path.is_file() or path.is_symlink() or path.parent.is_symlink():
            raise StorageFormatError("Upgrade requires an existing native v2 knowledge base")
        try:
            connection = sqlite3.connect(f"{path.as_uri()}?mode=rw", uri=True, isolation_level=None)
        except sqlite3.Error as error:
            raise StorageFormatError("Cannot open knowledge-base storage for upgrade") from error
        try:
            _preserve_wal(connection)
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("BEGIN IMMEDIATE")
            identity = _validate(connection, validated_identity, allow_predecessor=True)
            schema, writer, capabilities = connection.execute(
                "SELECT schema_version,minimum_writer_version,required_capabilities FROM ukb_meta"
            ).fetchone()
            required = frozenset(json.loads(capabilities))
            if schema == SCHEMA_VERSION and required == CAPABILITIES:
                connection.rollback()
                return DatabaseMigration(identity, None)
            spec = predecessor_schema(schema, required)
            if spec is None:
                raise StorageFormatError(f"Unsupported schema {schema} predecessor")
            expected_writer, expected_caps, expected_digest = spec
            if (
                writer != expected_writer
                or required != expected_caps
                or connection.execute(
                    "SELECT version FROM ukb_schema_versions WHERE component='ultrakb'"
                ).fetchone()
                != (schema,)
                or schema_digest(connection) != expected_digest
                or connection.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise StorageFormatError(f"Unsupported or altered schema {schema} predecessor")
            rebuild_ledger = "unit-deferred-pages-v1" not in required
            statements = (
                (RECOGNITION_SCHEMA if schema == 39 else ())
                + (LEGACY_DIAGNOSTICS_SCHEMA if schema <= 40 else ())
                + (DEFERRED_RETRY_SCHEMA if schema <= 41 else ())
                + (DEFERRED_PAGE_IDENTITY_UPGRADE if rebuild_ledger else ())
                + (ARTIFACT_EPOCH_GROUPS,)
            )
            for statement in statements:
                connection.execute(statement)
            if rebuild_ledger and schema >= 41:
                from .diagnostics_store import restore_colliding_deferred_pages

                restore_colliding_deferred_pages(connection)
            connection.execute("INSERT INTO ukb_artifact_epoch_groups " + LEGACY_DOCUMENT_GROUPS)
            connection.execute(
                "UPDATE ukb_meta SET schema_version=?, minimum_writer_version=?, "
                "required_capabilities=? WHERE singleton=1",
                (SCHEMA_VERSION, WRITER_VERSION, json.dumps(sorted(CAPABILITIES))),
            )
            connection.execute(
                "UPDATE ukb_schema_versions SET version=? WHERE component='ultrakb'",
                (SCHEMA_VERSION,),
            )
            _validate(connection, identity)
            connection.commit()
            return DatabaseMigration(identity, schema)
        except sqlite3.Error as error:
            connection.rollback()
            raise StorageFormatError(f"Knowledge-base schema upgrade failed: {error}") from error
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
