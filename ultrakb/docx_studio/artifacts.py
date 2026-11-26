"""Studio's immutable artifact reader and compatibility with older file copies."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ultrakb.lifecycle import read_lifecycle
from ultrakb.storage.artifact_store import ArtifactStore
from ultrakb.storage.database import open_database


@contextmanager
def studio_artifacts(kb_dir: Path) -> Iterator[ArtifactStore]:
    with read_lifecycle(kb_dir), open_database(kb_dir, read_only=True) as db:
        yield ArtifactStore(kb_dir, db.identity)


def legacy_file(root: Path, relative: str) -> Path:
    path = root / relative
    for part in (path, *path.parents):
        if part == root:
            break
        if part.is_symlink():
            raise FileNotFoundError(relative)
    return path
