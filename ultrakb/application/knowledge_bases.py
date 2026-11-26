"""Knowledge-base creation, reopening and inventory shared by all entry points."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ultrakb.config import load_config, register_kb, register_kb_alias, validate_runtime_config
from ultrakb.knowledge_scope import KnowledgeScope, resolve_scope
from ultrakb.storage.database import DatabaseIdentity, StorageFormatError

from .storage_creation import initialize_kb as initialize_kb


def display_document_type(raw_type: str) -> str:
    if raw_type in {"long_pdf", "pageindex_cloud"}:
        return "pageindex"
    if raw_type in {
        "pdf",
        "docx",
        "md",
        "markdown",
        "html",
        "htm",
        "txt",
        "csv",
        "pptx",
        "xlsx",
        "xls",
    }:
        return "short"
    return raw_type


def open_kb(kb_dir: Path) -> Path:
    root = kb_dir.expanduser().resolve()
    from ultrakb.kb_format import require_current_kb
    from ultrakb.lifecycle import read_lifecycle

    require_current_kb(root)
    with read_lifecycle(root):
        _validate_open_config(root)
        register_kb(root)
    return root


def _validate_open_config(root: Path) -> None:
    path = root / ".ultrakb/config.yaml"
    if not path.is_file():
        raise ValueError(f"Knowledge base configuration is missing: {root}")
    validate_runtime_config(load_config(path), allow_inherited=True)


def open_workspace(
    kb_dir: Path,
    *,
    register_as: str | None = None,
    expected: DatabaseIdentity | None = None,
    require_identity: bool = False,
) -> int | None:
    """Open a workbench KB for use and return the schema migrated by this request, if any."""
    from ultrakb.lifecycle import current_generation, expected_generation, read_lifecycle
    from ultrakb.storage.database import open_database
    from ultrakb.storage.upgrade import migrate_database

    root = kb_dir.expanduser().resolve()
    with read_lifecycle(root), open_database(root, expected=expected, read_only=True) as db:
        if require_identity and expected is None:
            raise StorageFormatError("无法确认列表中的知识库身份，请刷新列表后重新选择。")
        _validate_open_config(root)
        if not db.needs_upgrade:
            if register_as is not None:
                register_kb_alias(register_as, root)
            return None
        identity = db.identity
        generation = current_generation(root)

    # Release the shared lease before acquiring the exclusive migration lease.
    migration = migrate_database(root, expected=identity, generation=generation)
    if register_as is not None:
        with (
            expected_generation(root, generation),
            read_lifecycle(root, database_identity=identity),
        ):
            register_kb_alias(register_as, root)
    return migration.upgraded_from


def get_kb_list(
    kb_dir: Path, *, scope: KnowledgeScope | None = None, context=None
) -> dict[str, Any]:
    """Return a structured inventory of the knowledge base (REST ``/list``)."""
    scope = resolve_scope(kb_dir, scope)
    if scope.knowledge is None:
        raise ValueError("This operation requires a main-store knowledge base")
    selected = scope
    assert selected.knowledge is not None
    cancelled = context.cancelled if context else None
    from ultrakb.storage.coordination import storage_stage

    from .storage_inventory import knowledge_inventory

    with storage_stage(
        selected.kb_dir, selected.knowledge.identity, read_only=True, cancelled=cancelled
    ):
        return knowledge_inventory(selected)


def get_kb_status(
    kb_dir: Path, *, scope: KnowledgeScope | None = None, context=None
) -> dict[str, Any]:
    """Return structured status for the knowledge base (REST ``/status``)."""
    scope = resolve_scope(kb_dir, scope)
    if scope.knowledge is None:
        raise ValueError("This operation requires a main-store knowledge base")
    selected = scope
    assert selected.knowledge is not None
    cancelled = context.cancelled if context else None
    from ultrakb.storage.coordination import storage_stage

    from .storage_status import knowledge_status

    with storage_stage(
        selected.kb_dir, selected.knowledge.identity, read_only=True, cancelled=cancelled
    ):
        return knowledge_status(selected)
