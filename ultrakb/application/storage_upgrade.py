"""Explicit schema migration, shared by entrypoint adapters."""

from pathlib import Path

from ultrakb.storage.upgrade import upgrade_database


def upgrade_knowledge_storage(kb_dir):
    return upgrade_database(Path(kb_dir))
