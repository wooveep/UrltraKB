"""One explicit, atomic v2 predecessor upgrade. Normal opening never migrates."""

import hashlib
import json
import re
import sqlite3

from ultrakb.lifecycle import exclusive_lifecycle

from .database import (
    CAPABILITIES,
    SCHEMA_VERSION,
    WRITER_VERSION,
    StorageFormatError,
    _preserve_wal,
    _validate,
    database_path,
    require_sqlite,
)
from .recognition_schema import RECOGNITION_SCHEMA

PREDECESSOR_CAPABILITIES = frozenset({"cas-v1", "independent-commits-v1", "condb-tree-scope-v2"})
# Frozen before any recognition DDL; normalized sqlite_master has 224 objects.
PREDECESSOR_SCHEMA_DIGEST = "da3812ec7afa59cd6044c81d41d17ff6535f8b6aef2c1f8ec77469f3a58b89c6"


def schema_digest(connection):
    rows = [
        (kind, name, table, re.sub(r"\s+", " ", sql).strip())
        for kind, name, table, sql in connection.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE sql IS NOT NULL "
            "AND name NOT LIKE 'sqlite_%' ORDER BY type,name"
        )
    ]
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def upgrade_database(root):
    """Validate schema 39 under the exclusive lifecycle and commit all DDL together."""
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
            if (
                (schema, writer) != (39, 1)
                or set(json.loads(capabilities)) != PREDECESSOR_CAPABILITIES
                or connection.execute(
                    "SELECT version FROM ukb_schema_versions WHERE component='ultrakb'"
                ).fetchone()
                != (39,)
                or schema_digest(connection) != PREDECESSOR_SCHEMA_DIGEST
                or connection.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise StorageFormatError("Unsupported or altered schema 39 predecessor")
            for statement in RECOGNITION_SCHEMA:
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
