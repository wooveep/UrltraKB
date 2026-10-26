"""Explicit local distribution import/export, with bounded paths and complete hashes."""

import hashlib
import os
import shutil
import stat
import zipfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from ultrakb.locks import _fsync_directory

from .local import LocalOcrUnavailable, installed_profile, profile_root


def validate_distribution(root, *, check_stop=lambda: None):
    root, manifest = installed_profile(root)
    for name, expected in manifest["artifacts"].items():
        check_stop()
        path = root / name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise LocalOcrUnavailable("A CPU distribution artifact failed integrity verification")
    return root, manifest


def export_cpu_package(destination, *, root=None, check_stop=lambda: None):
    root, manifest = validate_distribution(root or profile_root(), check_stop=check_stop)
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    try:
        with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            for name in ("profile.json", *manifest["artifacts"]):
                check_stop()
                archive.write(root / name, name)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return {
        "path": str(destination),
        "profile_id": manifest["profile_id"],
        "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
    }


def import_cpu_package(package, *, destination=None, check_stop=lambda: None):
    """Validate and self-check the package before atomically installing it."""
    destination = Path(destination) if destination else profile_root()
    if destination.exists():
        raise FileExistsError("An existing CPU installation is never overwritten")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".cpu-import-", dir=destination.parent) as temporary:
        root = Path(temporary) / "profile"
        root.mkdir()
        with zipfile.ZipFile(package) as archive:
            entries = archive.infolist()
            if len(entries) > 30000 or sum(info.file_size for info in entries) > 2 * 1024**3:
                raise ValueError("CPU package exceeds the fixed distribution limit")
            seen = set()
            for info in entries:
                check_stop()
                name = PurePosixPath(info.filename)
                if (
                    name.is_absolute()
                    or ".." in name.parts
                    or ":" in info.filename
                    or "\\" in info.filename
                    or info.filename in seen
                    or stat.S_ISLNK(info.external_attr >> 16)
                ):
                    raise ValueError("Unsafe or duplicate CPU package path")
                seen.add(info.filename)
                path = root / name
                if info.is_dir():
                    path.mkdir(parents=True, exist_ok=True)
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as source, path.open("xb") as target:
                        shutil.copyfileobj(source, target, 1024 * 1024)
                    path.chmod((info.external_attr >> 16) & 0o777 or 0o600)
        _, manifest = validate_distribution(root, check_stop=check_stop)
        expected = {"profile.json", *manifest["artifacts"]}
        if {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()} != expected:
            raise ValueError("CPU package contains unrecorded executable or data files")
        from .cpu_self_check import self_check

        self_check(root, check_stop=check_stop)
        check_stop()
        os.rename(root, destination)
        _fsync_directory(destination.parent)
    return installed_profile(destination)
