"""Private task inputs with parent/worker leases and restart-time orphan cleanup."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import stat
import sys
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import portalocker

from ultrakb.locks import atomic_write_json, file_write_lock


def _lease(path: Path) -> portalocker.Lock:
    # These are resource lifetimes, not thread/task-reentrant KB authority.
    # A manager may create its handle on one thread and release it on another.
    return portalocker.Lock(
        path, mode="a", timeout=0, flags=portalocker.LOCK_EX | portalocker.LOCK_NB
    )


def _local(path: Path) -> bool:
    return not path.is_symlink() and path.resolve() == path


def _retry_readonly(operation, path, error_info):
    """Office's Windows profile can contain read-only shell folders and files."""
    error = error_info[1]
    if (
        sys.platform != "win32"
        or not isinstance(error, PermissionError)
        or operation not in {os.unlink, os.rmdir}
    ):
        raise error
    attributes = getattr(os.lstat(path), "st_file_attributes", 0)
    if (
        not attributes & stat.FILE_ATTRIBUTE_READONLY
        or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise error
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    operation(path)


def _reap_locked(group: Path) -> bool:
    """Caller holds the collection gate; new workers cannot attach during removal."""
    if not group.is_dir() or not _local(group):
        return False
    if not _local(group / "owner.json"):
        return False
    try:
        if json.loads((group / "owner.json").read_text("utf-8")) != {
            "version": 1,
            "owner": group.name,
        }:
            return False
    except (OSError, ValueError):
        return False
    leases = group / "leases"
    data = group / "data"
    if not _local(leases) or not _local(data):
        return False
    for path in leases.iterdir():
        if not path.is_file() or not _local(path):
            return False
        try:
            # Every attachment requires the collection gate. A released lease
            # cannot be taken again during this scan, so one handle suffices.
            with _lease(path):
                pass
        except portalocker.exceptions.LockException:
            return False  # A live parent or worker still owns this input.
    if data.exists():
        shutil.rmtree(data, onerror=_retry_readonly)
    # Windows requires all lease handles closed before removal.
    shutil.rmtree(group, onerror=_retry_readonly)
    return True


def reap_orphaned_inputs(group: Path) -> None:
    base = group.parent
    if not _local(base) or not re.fullmatch(r"[0-9a-f]{32}", group.name):
        return
    with file_write_lock(base / ".collection.lock"):
        _reap_locked(group)


def _reap_previous_groups(base: Path) -> None:
    # Starting up without prior inputs must not create any private storage.
    if not base.is_dir() or not _local(base):
        return
    with file_write_lock(base / ".collection.lock"):
        for previous in base.iterdir():
            if re.fullmatch(r"[0-9a-f]{32}", previous.name):
                try:
                    _reap_locked(previous)
                except OSError:
                    logging.getLogger(__name__).warning("Previous task input cleanup failed")


class InputStore:
    """One application's private roots, lazily initialized on first task execution."""

    def __init__(self, history_dir: Path) -> None:
        self._base = history_dir / ".inputs"
        self._lock = threading.Lock()
        self._initialized = False
        self.group: Path | None = None
        self._owner: portalocker.Lock | None = None
        self._name: str | None = None
        try:
            _reap_previous_groups(self._base)
        except OSError:
            logging.getLogger(__name__).warning("Task input storage scan failed")

    @property
    def initialized(self) -> bool:
        """Whether private input storage has been materialized on disk."""
        return self._initialized

    def ensure_initialized(self) -> Path:
        """Materialize private input storage and acquire the manager lease lazily."""
        with self._lock:
            if self._initialized and self._name is not None:
                return Path(self._name)
            base = self._base
            if not _local(base):
                raise ValueError("Task input storage must remain in its history directory")
            base.mkdir(parents=True, exist_ok=True, mode=0o700)
            with file_write_lock(base / ".collection.lock"):
                group = base / uuid.uuid4().hex
                group.mkdir(mode=0o700)
                (group / "leases").mkdir(mode=0o700)
                owner = _lease(group / "leases/manager")
                owner.acquire()
                try:
                    atomic_write_json(group / "owner.json", {"version": 1, "owner": group.name})
                    (group / "data").mkdir(mode=0o700)
                except BaseException:
                    owner.release()
                    raise
                self.group = group
                self._owner = owner
                self._name = str(group / "data")
                self._initialized = True
            return Path(self._name)

    @property
    def name(self) -> str:
        return str(self.ensure_initialized())

    def cleanup(self) -> None:
        with self._lock:
            if not self._initialized:
                return
            owner = self._owner
            group = self.group
            self._owner = None
            self._name = None
            self._initialized = False
        if owner is not None:
            owner.release()
        if group is not None:
            reap_orphaned_inputs(group)


@contextmanager
def child_preparation(directory: Path | None) -> Iterator[None]:
    """Attach before using a unit's files; a dead parent's data cannot be revived."""
    if directory is None:
        yield
        return
    group = directory.parents[2]
    base = group.parent
    if directory.parents[1].name != "data" or not re.fullmatch(r"[0-9a-f]{32}", group.name):
        raise ValueError("Invalid task input location")
    owner = None
    try:
        with file_write_lock(base / ".collection.lock"):
            if not _local(directory) or not directory.is_dir():
                raise FileNotFoundError("Task input owner has exited")
            owner = _lease(group / "leases" / f"{directory.parent.name}-{directory.name}")
            owner.acquire()
        yield
    finally:
        if owner is not None:
            owner.release()
