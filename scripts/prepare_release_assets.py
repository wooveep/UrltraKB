"""Verify all four native build receipts before collecting GitHub Release assets."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

TARGETS = {
    "debian-amd64": ".deb",
    "debian-arm64": ".deb",
    "windows-x64": ".zip",
    "macos-arm64": ".zip",
}

# Output suffixes and the corresponding Tauri bundle locations. Windows
# portable archives are assembled from the binary and the staged sidecar.
DESKTOP_BUNDLES = {
    "debian-amd64": {"-desktop.deb": "deb/*.deb", "-desktop.AppImage": "appimage/*.AppImage"},
    "debian-arm64": {"-desktop.deb": "deb/*.deb", "-desktop.AppImage": "appimage/*.AppImage"},
    "windows-x64": {
        "-desktop-setup.exe": "nsis/*.exe",
        "-desktop.msi": "msi/*.msi",
        "-desktop-portable.zip": None,
    },
    "macos-arm64": {"-desktop.dmg": "dmg/*.dmg", "-desktop-app.zip": "macos/*.app"},
}

WINDOWS_LAUNCHER = r"""@echo off
setlocal
set "client=Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
for %%H in (HKLM HKCU) do (
  for %%V in (32 64) do (
    for /f "tokens=3" %%P in ('reg query "%%H\%client%" /v pv /reg:%%V 2^>nul') do (
      if not "%%P"=="0.0.0.0" goto launch
    )
  )
)
echo UltraKB requires the Microsoft Edge WebView2 Evergreen Runtime.
echo Download the x64 Evergreen Standalone Installer from:
echo https://developer.microsoft.com/microsoft-edge/webview2/#download-section
pause
exit /b 1
:launch
start "" "%~dp0UltraKB.exe"
"""


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_checksums(directory: Path) -> None:
    rows = [
        f"{digest(path)}  {path.name}\n"
        for path in sorted(directory.iterdir())
        if path.is_file() and path.name != "SHA256SUMS.txt"
    ]
    (directory / "SHA256SUMS.txt").write_text("".join(rows), encoding="utf-8")


def _verify_asset(asset: Path, checksum: str | None) -> None:
    if asset.is_symlink() or not asset.is_file() or digest(asset) != checksum:
        raise ValueError(f"Release asset missing or checksum mismatch: {asset.name}")


def _one_bundle(root: Path, pattern: str) -> Path:
    matches = [path for path in root.glob(pattern) if not path.is_symlink()]
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one Tauri bundle matching {pattern}")
    return matches[0]


def _portable_zip(destination: Path, executable: Path | None, sidecar: Path | None) -> None:
    if executable is None or not executable.is_file():
        raise ValueError("Windows portable bundle requires the Tauri executable")
    if sidecar is None or not (sidecar / "UltraKBDaemon.exe").is_file():
        raise ValueError("Windows portable bundle requires the frozen Sidecar")
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(executable, "UltraKB/UltraKB.exe")
        archive.writestr("UltraKB/Launch UltraKB.cmd", WINDOWS_LAUNCHER.replace("\n", "\r\n"))
        for path in sorted(sidecar.rglob("*")):
            if path.is_file():
                relative = path.relative_to(sidecar).as_posix()
                archive.write(path, f"UltraKB/resources/sidecar/{relative}")


def stage_desktop_assets(
    receipt_path: Path,
    bundles: Path,
    *,
    executable: Path | None = None,
    sidecar: Path | None = None,
) -> None:
    """Stage the desktop files beside the build receipt and record their exact checksums."""
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    target = receipt["target"]
    if target not in DESKTOP_BUNDLES:
        raise ValueError("Unexpected desktop build target")
    stem = f"UltraKB-{receipt['version']}-{target}"
    if receipt_path.name != stem + "-build.json":
        raise ValueError("Unexpected build receipt name")
    with tempfile.TemporaryDirectory(prefix=".desktop-assets-", dir=receipt_path.parent) as temp:
        directory = Path(temp)
        checksums = {}
        for suffix, pattern in DESKTOP_BUNDLES[target].items():
            destination = directory / (stem + suffix)
            if pattern is None:
                _portable_zip(destination, executable, sidecar)
            else:
                bundle = _one_bundle(bundles, pattern)
                if suffix == "-desktop-app.zip":
                    if not bundle.is_dir():
                        raise ValueError("Expected a macOS app bundle directory")
                    subprocess.run(
                        ["ditto", "-c", "-k", "--keepParent", str(bundle), str(destination)],
                        check=True,
                    )
                else:
                    shutil.copy2(bundle, destination)
            checksums[destination.name] = digest(destination)
        receipt["desktop_sha256"] = checksums
        for name in checksums:
            (directory / name).replace(receipt_path.with_name(name))
        staged_receipt = directory / receipt_path.name
        staged_receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        staged_receipt.replace(receipt_path)
        write_checksums(receipt_path.parent)


def collect(artifacts: Path, output: Path, tag: str, commit: str) -> None:
    if not re.fullmatch(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", tag):
        raise ValueError("A stable vMAJOR.MINOR.PATCH tag is required")
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
        raise ValueError("A complete source commit is required")
    selected = []
    seen = set()
    for path in sorted(artifacts.rglob("*-build.json")):
        receipt = json.loads(path.read_text(encoding="utf-8"))
        target = receipt.get("target")
        if target not in TARGETS or target in seen:
            raise ValueError("Unexpected or duplicate native build target")
        if receipt.get("version") != tag[1:] or receipt.get("commit") != commit:
            raise ValueError("Build identity does not match the release tag and commit")
        stem = f"UltraKB-{tag[1:]}-{target}"
        if path.name != stem + "-build.json":
            raise ValueError("Unexpected build receipt name")
        for suffix, key in [
            (TARGETS[target], "installer_sha256"),
            ("-source.zip", "source_sha256"),
        ]:
            asset = path.with_name(stem + suffix)
            _verify_asset(asset, receipt.get(key))
            selected.append(asset)
        desktop = receipt.get("desktop_sha256")
        expected = {stem + suffix for suffix in DESKTOP_BUNDLES[target]}
        if not isinstance(desktop, dict) or desktop.keys() != expected:
            raise ValueError(f"Missing or unexpected Tauri bundles for {target}")
        for name, checksum in desktop.items():
            asset = path.with_name(name)
            _verify_asset(asset, checksum)
            selected.append(asset)
        selected.append(path)
        seen.add(target)
    if seen != set(TARGETS):
        raise ValueError("All four native build targets are required before publication")
    output.mkdir(parents=True, exist_ok=False)
    for asset in selected:
        shutil.copy2(asset, output / asset.name)
    write_checksums(output)


def main() -> None:
    if sys.argv[1:2] == ["verify-materials"]:
        from scripts.package_desktop import verify_materials_archive

        parser = argparse.ArgumentParser(description="Verify the composed corresponding-source ZIP")
        parser.add_argument("--directory", type=Path, required=True)
        parser.add_argument("--tag", required=True)
        parser.add_argument("--commit", required=True)
        args = parser.parse_args(sys.argv[2:])
        if not re.fullmatch(r"v\d+\.\d+\.\d+", args.tag):
            parser.error("Expected a stable release tag")
        version = args.tag[1:]
        verify_materials_archive(
            args.directory / f"UltraKB-{version}-materials.zip",
            {"version": version, "commit": args.commit},
        )
        write_checksums(args.directory)
        return
    if sys.argv[1:2] == ["stage"]:
        parser = argparse.ArgumentParser(description=stage_desktop_assets.__doc__)
        parser.add_argument("--receipt", type=Path, required=True)
        parser.add_argument("--bundles", type=Path, required=True)
        parser.add_argument("--desktop-executable", type=Path)
        parser.add_argument("--sidecar", type=Path)
        args = parser.parse_args(sys.argv[2:])
        stage_desktop_assets(
            args.receipt,
            args.bundles,
            executable=args.desktop_executable,
            sidecar=args.sidecar,
        )
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    collect(args.artifacts, args.output, args.tag, args.commit)


if __name__ == "__main__":
    main()
