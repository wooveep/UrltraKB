"""Publication requires matching, intact installers from every supported target."""

import hashlib
import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.package_desktop import verify_materials_archive
from scripts.package_installers import stage_distribution
from scripts.prepare_release_assets import TARGETS, collect, stage_desktop_assets
from ultrakb.distribution import DistributionError, ReleaseFile, read_distribution

DESKTOP_SUFFIXES = {
    "debian-amd64": ("-desktop.deb", "-desktop.AppImage"),
    "debian-arm64": ("-desktop.deb", "-desktop.AppImage"),
    "windows-x64": ("-desktop-setup.exe", "-desktop.msi", "-desktop-portable.zip"),
    "macos-arm64": ("-desktop.dmg", "-desktop-app.zip"),
}


def test_frozen_windows_inventory_tracks_only_known_redistributable_system_dlls(
    tmp_path, monkeypatch
):
    source = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(source / "scripts"))
    from scripts import inventory_desktop

    windows = tmp_path / "Windows"
    system = windows / "System32"
    system.mkdir(parents=True)
    runtime = system / "MSVCP140_1.dll"
    runtime.write_bytes(b"redistributable input")
    other = system / "kernel32.dll"
    other.write_bytes(b"system input")
    unrelated = tmp_path / runtime.name
    unrelated.write_bytes(b"unrelated input")

    def version_info(filename, subblock):
        assert (filename, subblock) == (str(runtime), "\\")
        return {"FileVersionMS": 14 << 16 | 44, "FileVersionLS": 35211 << 16}

    monkeypatch.setenv("SystemRoot", str(windows))
    monkeypatch.setattr(
        inventory_desktop, "sys", SimpleNamespace(platform="win32", base_prefix=sys.base_prefix)
    )
    monkeypatch.setitem(
        sys.modules,
        "win32api",
        SimpleNamespace(
            GetFileVersionInfo=version_info,
            HIWORD=lambda part: part >> 16,
            LOWORD=lambda part: part & 0xFFFF,
        ),
    )
    inputs = inventory_desktop.Inputs(source, {"version": "2.0.0", "commit": "a" * 40})
    assert inputs.record(str(runtime)) == {
        "component": "runtime/Microsoft-Visual-C++@14.44.35211.0",
        "input": "System32/MSVCP140_1.dll",
        "input_sha256": hashlib.sha256(runtime.read_bytes()).hexdigest(),
    }
    for unowned in (other, unrelated):
        with pytest.raises(ValueError, match="No component owns collected input"):
            inputs.owner(unowned)


def _artifacts(tmp_path):
    artifacts = tmp_path / "artifacts"
    for target, extension in TARGETS.items():
        folder = artifacts / target / "commit"
        folder.mkdir(parents=True)
        stem = f"UltraKB-1.0.0-{target}"
        receipt = {"version": "1.0.0", "commit": "a" * 40, "target": target}
        for suffix, key in [(extension, "installer_sha256"), ("-source.zip", "source_sha256")]:
            content = (target + suffix).encode()
            (folder / (stem + suffix)).write_bytes(content)
            receipt[key] = hashlib.sha256(content).hexdigest()
        receipt["desktop_sha256"] = {}
        for suffix in DESKTOP_SUFFIXES[target]:
            name = stem + suffix
            content = name.encode()
            (folder / name).write_bytes(content)
            receipt["desktop_sha256"][name] = hashlib.sha256(content).hexdigest()
        (folder / (stem + "-build.json")).write_text(json.dumps(receipt))
    return artifacts


def test_release_collects_four_installers_with_sources_and_verified_checksums(tmp_path):
    artifacts = _artifacts(tmp_path)
    output = tmp_path / "release"
    collect(artifacts, output, "v1.0.0", "a" * 40)
    gui_names = {
        f"UltraKB-1.0.0-{target}{suffix}"
        for target, suffixes in DESKTOP_SUFFIXES.items()
        for suffix in suffixes
    }
    assert gui_names <= {p.name for p in output.iterdir()}
    assert len(list(output.iterdir())) == 13 + len(gui_names)
    for row in (output / "SHA256SUMS.txt").read_text().splitlines():
        checksum, name = row.split("  ")
        assert hashlib.sha256((output / name).read_bytes()).hexdigest() == checksum
    assert len(list(output.glob("*-build.json"))) == 4


@pytest.mark.parametrize(
    "defect", ["missing", "corrupt", "commit", "version", "duplicate", "no_gui", "changed_gui"]
)
def test_release_refuses_incomplete_or_mixed_builds(tmp_path, defect):
    artifacts = _artifacts(tmp_path)
    path = next(artifacts.rglob("*-build.json"))
    receipt = json.loads(path.read_text())
    if defect == "missing":
        path.unlink()
    elif defect == "corrupt":
        path.with_name(path.name.replace("-build.json", "-source.zip")).write_bytes(b"changed")
    elif defect == "duplicate":
        (artifacts / path.name).write_text(path.read_text())
    elif defect == "no_gui":
        receipt.pop("desktop_sha256")
        path.write_text(json.dumps(receipt))
    elif defect == "changed_gui":
        path.with_name(next(iter(receipt["desktop_sha256"]))).write_bytes(b"changed")
    else:
        receipt[defect] = "b" * 40 if defect == "commit" else "0.1.dev1+g123456789abc"
        path.write_text(json.dumps(receipt))
    output = tmp_path / "release"
    with pytest.raises(ValueError):
        collect(artifacts, output, "v1.0.0", "a" * 40)
    assert not output.exists()


def test_stage_windows_installs_and_portable_bundle(tmp_path):
    artifacts = _artifacts(tmp_path)
    receipt = next(artifacts.rglob("*-windows-x64-build.json"))
    bundles = tmp_path / "bundles"
    for name in ("nsis/UltraKB-setup.exe", "msi/UltraKB.msi"):
        path = bundles / name
        path.parent.mkdir(parents=True)
        path.write_bytes(name.encode())
    executable = tmp_path / "ultrakb-desktop.exe"
    executable.write_bytes(b"tauri")
    sidecar = tmp_path / "sidecar"
    (sidecar / "_internal").mkdir(parents=True)
    (sidecar / "UltraKBDaemon.exe").write_bytes(b"sidecar")
    (sidecar / "_internal" / "runtime.dll").write_bytes(b"runtime")

    stage_desktop_assets(receipt, bundles, executable=executable, sidecar=sidecar)
    release = tmp_path / "release"
    collect(artifacts, release, "v1.0.0", "a" * 40)
    assert (release / "UltraKB-1.0.0-windows-x64-desktop-setup.exe").read_bytes() == (
        b"nsis/UltraKB-setup.exe"
    )
    with zipfile.ZipFile(release / "UltraKB-1.0.0-windows-x64-desktop-portable.zip") as archive:
        assert archive.read("UltraKB/UltraKB.exe") == b"tauri"
        assert archive.read("UltraKB/resources/sidecar/UltraKBDaemon.exe") == b"sidecar"
        assert archive.read("UltraKB/resources/sidecar/_internal/runtime.dll") == b"runtime"
        assert b"WebView2" in archive.read("UltraKB/Launch UltraKB.cmd")
    assert receipt.name in receipt.with_name("SHA256SUMS.txt").read_text()


def test_stage_missing_debian_bundle_preserves_receipt(tmp_path):
    artifacts = _artifacts(tmp_path)
    receipt = next(artifacts.rglob("*-debian-amd64-build.json"))
    original = receipt.read_bytes()
    bundles = tmp_path / "bundles"
    (bundles / "deb").mkdir(parents=True)
    (bundles / "deb" / "UltraKB.deb").write_bytes(b"deb")

    with pytest.raises(ValueError, match="appimage"):
        stage_desktop_assets(receipt, bundles)
    assert receipt.read_bytes() == original
    assert receipt.with_name(receipt.name.replace("-build.json", "-desktop.deb")).read_bytes() == (
        b"UltraKB-1.0.0-debian-amd64-desktop.deb"
    )


def test_installers_stage_a_matching_manifest_and_original_notices(tmp_path):
    source = tmp_path / "source"
    notice = source / "packaging/desktop/NOTICE.distribution.txt"
    notice.parent.mkdir(parents=True)
    notice.write_text("Distribution notice", encoding="utf-8")
    (source / "LICENSE").write_text("Original license", encoding="utf-8")
    program = tmp_path / "program"
    metadata = program / "_internal/pymupdf-1.dist-info"
    metadata.mkdir(parents=True)
    (metadata / "COPYING").write_text("PyMuPDF license", encoding="utf-8")
    identity = {"version": "2.0.0", "commit": "a" * 40}
    companion = ReleaseFile("UltraKB-2.0.0-source.zip", "source", 10, "b" * 64)

    distribution = read_distribution(
        stage_distribution(source, program, identity, companion), identity
    )
    assert distribution.source_archive == companion
    with distribution.open_file("UltraKB-LICENSE.txt") as license_file:
        assert license_file.read() == b"Original license"
    with (
        distribution.open_file("Python-runtime-licenses.zip") as archive,
        zipfile.ZipFile(archive) as licenses,
    ):
        assert licenses.read("pymupdf-1.dist-info/COPYING") == b"PyMuPDF license"


def test_split_delivery_archive_checks_exact_commit_and_archive_members(tmp_path):
    identity = {"version": "2.0.0", "commit": "a" * 40}
    path = tmp_path / "UltraKB-2.0.0-materials.zip"
    files = []
    with zipfile.ZipFile(path, "w") as archive:
        for kind in ("source", "licenses", "notice", "components", "build"):
            name = f"{kind}.txt"
            content = kind.encode()
            files.append(
                {
                    "name": name,
                    "kind": kind,
                    "size": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(),
                }
            )
            archive.writestr(f"UltraKB/distribution/{name}", content)
        archive.writestr(
            "UltraKB/distribution/release.json",
            json.dumps({"schema": 1, **identity, "files": files}),
        )
    verify_materials_archive(path, identity)
    with pytest.raises(DistributionError) as error:
        verify_materials_archive(path, {**identity, "commit": "b" * 40})
    assert "do not match this installation" in str(error.value.__cause__)
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("unexpected.txt", "Extra content")
    with pytest.raises(ValueError, match="Archive members"):
        verify_materials_archive(path, identity)
