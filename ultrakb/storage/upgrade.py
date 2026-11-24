"""Explicit, atomic v2 predecessor upgrades (v39/v40 -> v41). Normal opening never migrates."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from ultrakb.lifecycle import exclusive_lifecycle

from .database import (
    CAPABILITIES,
    SCHEMA_VERSION,
    WRITER_VERSION,
    DatabaseIdentity,
    StorageFormatError,
    _preserve_wal,
    _validate,
    database_path,
    require_sqlite,
)
from .diagnostics_schema import DIAGNOSTICS_SCHEMA
from .recognition_schema import RECOGNITION_SCHEMA

PREDECESSOR_39_CAPABILITIES = frozenset({"cas-v1", "independent-commits-v1", "condb-tree-scope-v2"})
# Frozen before any recognition DDL; normalized sqlite_master has 224 objects.
PREDECESSOR_39_SCHEMA_DIGEST = "da3812ec7afa59cd6044c81d41d17ff6535f8b6aef2c1f8ec77469f3a58b89c6"

PREDECESSOR_40_CAPABILITIES = frozenset(
    {"cas-v1", "independent-commits-v1", "condb-tree-scope-v2", "pdf-recognition-v1"}
)
# Frozen at v40 (before ingest-diagnostics-v1 DDL).
PREDECESSOR_40_SCHEMA_DIGEST = "d54a1d3ecf89fa4b666e7cb6d5349a9f704b65130f5ba2421989a6e89c655dfb"

# Public aliases point to the immediate predecessor (v40).
PREDECESSOR_CAPABILITIES = PREDECESSOR_40_CAPABILITIES
PREDECESSOR_SCHEMA_DIGEST = PREDECESSOR_40_SCHEMA_DIGEST

PREDECESSOR_SCHEMAS: dict[int, tuple[int, frozenset[str], str]] = {
    39: (1, PREDECESSOR_39_CAPABILITIES, PREDECESSOR_39_SCHEMA_DIGEST),
    40: (2, PREDECESSOR_40_CAPABILITIES, PREDECESSOR_40_SCHEMA_DIGEST),
}


def schema_digest(connection: sqlite3.Connection) -> str:
    rows = [
        (kind, name, table, re.sub(r"\s+", " ", sql).strip())
        for kind, name, table, sql in connection.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE sql IS NOT NULL "
            "AND name NOT LIKE 'sqlite_%' ORDER BY type,name"
        )
    ]
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def upgrade_database(root: Path) -> DatabaseIdentity:
    """Validate schema 39 or 40 under the exclusive lifecycle and commit all DDL atomically."""
    require_sqlite()
    with exclusive_lifecycle(root):
        path = database_path(root)
        if not path.is_file() or path.is_symlink() or path.parent.is_symlink():
            raise StorageFormatError("Upgrade requires an existing native v2 knowledge base")
        connection = sqlite3.connect(f"{path.as_uri()}?mode=rw", uri=True, isolation_level=None)
        try:
            _preserve_wal(connection)
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("BEGIN IMMEDIATE")
            identity = _validate(connection, allow_predecessor=True)
            schema, writer, capabilities = connection.execute(
                "SELECT schema_version,minimum_writer_version,required_capabilities FROM ukb_meta"
            ).fetchone()
            if schema == SCHEMA_VERSION:
                connection.rollback()
                return identity
            spec = PREDECESSOR_SCHEMAS.get(schema)
            if spec is None:
                raise StorageFormatError(f"Unsupported schema {schema} predecessor")
            expected_writer, expected_caps, expected_digest = spec
            if (
                writer != expected_writer
                or set(json.loads(capabilities)) != expected_caps
                or connection.execute(
                    "SELECT version FROM ukb_schema_versions WHERE component='ultrakb'"
                ).fetchone()
                != (schema,)
                or schema_digest(connection) != expected_digest
                or connection.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise StorageFormatError(f"Unsupported or altered schema {schema} predecessor")
            statements: tuple[str, ...] = (
                RECOGNITION_SCHEMA + DIAGNOSTICS_SCHEMA if schema == 39 else DIAGNOSTICS_SCHEMA
            )
            for statement in statements:
                connection.execute(statement)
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
            return identity
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
