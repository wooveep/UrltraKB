"""Make installable artifacts from a verified native program inventory.

Keep exact source and build evidence alongside the installer. Comprehensive
third-party materials use assemble_distribution/package_desktop separately.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

try:
    from scripts.desktop_platform import desktop_target
    from scripts.export_desktop_source import verify_source
    from scripts.macos_bundle import stage_macos
    from scripts.package_desktop import _program_copy, digest, record, write_split_manifest
except ModuleNotFoundError:
    from desktop_platform import desktop_target
    from export_desktop_source import verify_source
    from macos_bundle import stage_macos
    from package_desktop import _program_copy, digest, record, write_split_manifest

from ultrakb.distribution import ReleaseFile

DEBIAN_DEPENDS = (
    "libc6 (>= 2.41), libstdc++6, libgcc-s1, libglib2.0-0t64, libdbus-1-3, "
    "libfontconfig1, libsqlite3-0, zlib1g"
)
OFFICE_DEPENDS = ", libcairo2, libcups2t64, libnss3, libsm6, libice6, libxinerama1, libxslt1.1"


def write(path: Path, content: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    path.chmod(mode)


def stage_debian(program: Path, root: Path, source: Path, identity: dict, arch: str) -> None:
    """Install under /opt with stable Sidecar, CLI and REST launchers."""
    installed = root / "opt/ultrakb"
    installed.parent.mkdir(parents=True)
    shutil.move(program, installed)
    for command, executable in {
        "ultrakb": "UltraKBCLI",
        "ultrakb-daemon": "UltraKBDaemon",
        "ultrakb-api": "UltraKBAPI",
    }.items():
        write(
            root / "usr/bin" / command, f'#!/bin/sh\nexec /opt/ultrakb/{executable} "$@"\n', 0o755
        )
    icon = root / "usr/share/icons/hicolor/scalable/apps/ultrakb.svg"
    icon.parent.mkdir(parents=True)
    shutil.copy2(source / "assets/brand/ultrakb-app-icon.svg", icon)
    write(root / "usr/share/doc/ultrakb/copyright", (source / "LICENSE").read_text("utf-8"))
    # PEP 440's .dev must sort before the corresponding Debian release.
    version = identity["version"].replace(".dev", "~dev")
    size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file()) // 1024 + 1
    dependencies = DEBIAN_DEPENDS
    if (installed / "_internal/office/ultrakb-office.json").is_file():
        dependencies += OFFICE_DEPENDS
    write(
        root / "DEBIAN/control",
        f"Package: ultrakb\nVersion: {version}\nArchitecture: {arch}\n"
        "Maintainer: UltraKB maintainers <noreply@github.com>\n"
        "Section: utils\nPriority: optional\n"
        f"Installed-Size: {size}\nDepends: {dependencies}\n"
        "Homepage: https://github.com/wooveep/UrltraKB\n"
        "Description: UltraKB local knowledge-base Sidecar and CLI\n"
        " Includes ultrakb-daemon Sidecar, CLI and REST entry points.\n",
    )


def source_archive(source: Path, target: Path) -> None:
    export = json.loads((source / "source-export.json").read_text("utf-8"))
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted({*export["files"], "source-export.json"}):
            archive.write(source / name, "program-source/" + name)


def stage_distribution(source: Path, program: Path, identity: dict, companion: ReleaseFile) -> Path:
    directory = program / "distribution"
    directory.mkdir()
    license_file = directory / "UltraKB-LICENSE.txt"
    notice = directory / "UltraKB-NOTICE.txt"
    shutil.copy2(source / "LICENSE", license_file)
    shutil.copy2(source / "packaging/desktop/NOTICE.distribution.txt", notice)
    licenses = directory / "Python-runtime-licenses.zip"
    with zipfile.ZipFile(licenses, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        internal = program / "_internal"
        for metadata in sorted(internal.glob("*.dist-info")):
            for path in sorted(metadata.rglob("*")):
                if not path.is_file():
                    continue
                if path.name.lower().startswith(
                    ("license", "copying", "notice", "copyright")
                ) or any(
                    part in {"licenses", "license_files"}
                    for part in path.relative_to(metadata).parts
                ):
                    archive.write(path, path.relative_to(internal).as_posix())
    write_split_manifest(
        directory,
        identity,
        companion,
        [
            record(license_file, "licenses"),
            record(licenses, "licenses"),
            record(notice, "notice"),
        ],
    )
    return directory


def package(source: Path, program: Path, inventory: dict, output: Path) -> Path:
    identity = verify_source(source)
    channel = "development build" if ".dev" in identity["version"] else "release"
    target = desktop_target(inventory["platform"]["system"], inventory["platform"]["machine"])
    if target != desktop_target():
        raise ValueError("Installer packaging must run on the inventoried native host")
    output.mkdir(parents=True, exist_ok=True)
    stem = f"UltraKB-{identity['version']}-{target.name}"
    extension = ".deb" if target.deb_arch else ".zip"
    names = [stem + extension, stem + "-source.zip", stem + "-build.json"]
    distribution_name = stem + "-distribution"
    if any((output / name).exists() for name in (*names, distribution_name)):
        raise FileExistsError("Build artifacts already exist; select a fresh output directory")
    with tempfile.TemporaryDirectory(prefix="installer-", dir=output) as temporary:
        work = Path(temporary)
        staged = work / "UltraKB"
        _program_copy(program, inventory, staged, identity)
        source_archive(source, work / names[1])
        source_record = record(work / names[1], "source")
        distribution = stage_distribution(source, staged, identity, source_record)
        shutil.copytree(distribution, work / distribution_name)
        write(
            staged / "BUILD-NOTICE.txt",
            f"UltraKB {channel} {identity['version']}\nCommit: {identity['commit']}\n"
            f"Target: {target.name}\nSource: {source_record.name}\n"
            f"Source SHA256: {source_record.sha256}\n"
            "Built automatically from locked inputs; exact application source accompanies it.\n"
            "Reviewed source/license release materials are assembled separately using\n"
            "packaging/desktop/DISTRIBUTION.md.\n",
        )
        shutil.copy2(source / "LICENSE", staged / "LICENSE")
        artifact = work / names[0]
        if target.deb_arch:
            root = work / "debian"
            stage_debian(staged, root, source, identity, target.deb_arch)
            subprocess.run(
                ["dpkg-deb", "--build", "--root-owner-group", "-Zxz", str(root), str(artifact)],
                check=True,
            )
            # Exercise actual extraction and validate the packaged payload, not just staging.
            unpacked = work / "unpacked"
            subprocess.run(["dpkg-deb", "--extract", str(artifact), str(unpacked)], check=True)
            installed = unpacked / "opt/ultrakb"
        elif target.system == "Darwin":
            app = work / "UltraKB.app"
            stage_macos(staged, app, identity, inventory)
            subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
            subprocess.run(
                ["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(app), str(artifact)],
                check=True,
            )
            unpacked = work / "unpacked"
            subprocess.run(["ditto", "-x", "-k", str(artifact), str(unpacked)], check=True)
            installed = unpacked / "UltraKB.app/Contents/MacOS"
        else:
            with zipfile.ZipFile(artifact, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for path in sorted(staged.rglob("*")):
                    if path.is_file():
                        archive.write(path, "UltraKB/" + path.relative_to(staged).as_posix())
            unpacked = work / "unpacked"
            with zipfile.ZipFile(artifact) as archive:
                archive.extractall(unpacked)
            installed = unpacked / "UltraKB"
        # Signing changes Mach-O signatures; compare extraction against the signed staging tree.
        original = (
            work / "UltraKB.app"
            if target.system == "Darwin"
            else work / "debian/opt/ultrakb"
            if target.deb_arch
            else staged
        )
        extracted = unpacked / "UltraKB.app" if target.system == "Darwin" else installed
        for path in original.rglob("*"):
            if path.is_file() and digest(path) != digest(extracted / path.relative_to(original)):
                raise ValueError(f"Installer content differs from staging: {path.name}")
        suffix = ".exe" if target.system == "Windows" else ""
        subprocess.run([str(installed / ("UltraKBCLI" + suffix)), "--help"], check=True)
        subprocess.run([str(installed / ("UltraKBDaemon" + suffix)), "--help"], check=True)
        evidence = {
            **identity,
            "target": target.name,
            "runtime": "tauri-v2-sidecar",
            "scope": f"Automated {channel}; third-party release materials unaudited",
            "inventory": inventory,
            "installer_sha256": digest(artifact),
            "source_sha256": source_record.sha256,
            "macos_signing": "ad-hoc; not notarized" if target.system == "Darwin" else None,
        }
        write(work / names[2], json.dumps(evidence, indent=2) + "\n")
        if verify_source(source) != identity:
            raise ValueError("Source changed while packaging")
        for name in (*names, distribution_name):
            (work / name).rename(output / name)
    return output / names[0]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "program", "inventory", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    result = package(
        args.source.resolve(),
        args.program.resolve(),
        json.loads(args.inventory.read_text("utf-8")),
        args.output.resolve(),
    )
    print(result)


if __name__ == "__main__":
    main()
