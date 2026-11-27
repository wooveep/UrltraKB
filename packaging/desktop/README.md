# UltraKB desktop builds and split delivery

## Four-platform GitHub releases

The `Desktop packages` workflow builds the UltraKB 2.0.0 Tauri desktop and
its bundled Python Sidecar from committed sources and pinned dependencies.
The CPython 3.12.13 builds and SHA256 hashes are pinned in
[`cpython-20260623.json`](cpython-20260623.json). The freezer verifies the SQLite
version and WAL configuration inside the resulting Sidecar.

| Output | Native build environment | Installation |
| --- | --- | --- |
| `UltraKB-VERSION-debian-amd64-desktop.deb` or `-desktop.AppImage` | Debian 13, x86_64 | Install the `.deb` with `apt`, or mark the AppImage executable and launch it |
| `UltraKB-VERSION-debian-arm64-desktop.deb` or `-desktop.AppImage` | Debian 13, ARM64 | Install the `.deb` with `apt`, or mark the AppImage executable and launch it |
| `UltraKB-VERSION-windows-x64-desktop-setup.exe`, `-desktop.msi` or `-desktop-portable.zip` | Windows x86_64 | Run an installer, or extract the portable ZIP and run `Launch UltraKB.cmd` |
| `UltraKB-VERSION-macos-arm64-desktop.dmg` or `-desktop-app.zip` | macOS ARM64 | Open or extract the bundle and move `UltraKB.app` to Applications |

Debian packages require glibc 2.41 or newer. The AppImage uses the system's
desktop libraries, including ALSA (`libasound2t64` on Debian 13). Windows
requires the Evergreen WebView2 Runtime. The portable launcher checks for it and shows the official
standalone installer link if it is missing. The macOS app targets Apple Silicon.
Separate CLI and Sidecar `.deb` or `.zip` files use the same platform names
without `-desktop` in the filenames.

The base bundle uses the built-in lightweight document parser. DOC/DOCX/PPT/PPTX
conversion can use a compatible local LibreOffice installation or a configured
parser provider. Linux and Windows builds include the locked CFB helper for
embedded compound documents.
See [Office runtime details](../../docs/office-ingest.md).

Pushes to `main`, `release/2.0.0`, and `v*` tags trigger builds. Manual builds can
select one platform or all four:

```sh
gh workflow run desktop-build.yml --repo wooveep/UrltraKB --ref release/2.0.0
gh workflow run desktop-build.yml --repo wooveep/UrltraKB --ref release/2.0.0 -f target=macos-arm64
make desktop
make bundle
make package  # Application wheel/sdist plus all four local SDK wheels
```

To prepare and verify only the native Office runtime before a full build, run
`python scripts/build_native_desktop.py --cache-dir /path/to/downloads --office-only`
from the locked development environment. This checks real DOC/DOCX/PPT/PPTX
conversion without freezing the application; Windows also requires Rust 1.95.0
for its process launcher.

All stages export `COMMIT=HEAD` by default; commit changes before building.
`BUILD_DIR` and `DIST_DIR` override `build/packages` and `dist`. Windows users
can run `python scripts/make_packages.py desktop` and `bundle` without Make.

CI smoke-tests the standalone CLI and Sidecar and starts the desktop from the
native installers and portable bundles. The Debian jobs use `apt` to install the
desktop `.deb` in a clean Debian container. The desktop checks verify a visible
window, a matching Sidecar and the public distribution manifest and downloads.

Branch builds are development artifacts retained in Actions for 14 days. An
exact stable tag such as `v2.0.0` sets the Sidecar and release version to `2.0.0`.
After the quality checks and all four native smoke tests pass, the release job
verifies each receipt's version, commit and SHA-256 hashes. It creates a draft
GitHub Release for the tag, uploads the desktop and CLI/Sidecar packages,
source exports, build receipts and `SHA256SUMS.txt`, then publishes it.

## Source and license materials

Runtime packages include the original UltraKB license, available Python package
license texts, a notice and a manifest with the version, commit and application
source archive checksum. The per-platform `-source.zip` archives include the
application source, vendored SDKs, lockfiles and build scripts from that commit.
See the [distribution guide](DISTRIBUTION.md) for upstream source references.

PageIndex, ChatIndex, ConDB and LiteLLM are built from tracked `vendor/` sources.
The root `uv.lock` resolves them as editable local dependencies. Both the build
script and PyInstaller spec verify their local versions, import paths and source
hashes. Source exports retain licenses, provenance and required resources; the
inventory attributes each collected file to its corresponding vendor component.
CNKI conversion uses the pinned PyMuPDF/MuPDF native runtime already needed for
PDF input. The freeze includes the converter worker, its hashable source helpers,
native libraries and PyMuPDF license metadata. No external CNKI reader or system
`mutool` is required. Converter provenance, the compatibility patch and platform
wheel hashes are in `ultrakb/cnki/assets/`; `uv.lock` pins the runtime dependency.
For Python wheel delivery, build and supply all five packages:

```sh
uv build vendor/LiteLLM --wheel --out-dir dist
uv build vendor/PageIndex --wheel --out-dir dist
uv build vendor/ChatIndex --wheel --out-dir dist
uv build vendor/ConDB --wheel --out-dir dist
uv build --wheel --out-dir dist
```

For pip-based source setup, install all four local dependencies alongside this
project. Local version suffixes prevent accidental fallback to registry releases.
See [the vendored dependency guide](../../docs/vendor-sdk.md).

Build on one of the four native hosts listed above. Use CPython
3.12.13, Rust 1.95.0, and the repository's frozen lock. First export the selected
committed source to a new directory:

```sh
.venv/bin/python scripts/export_desktop_source.py --commit HEAD --output /path/to/new-source
```

This reads Git objects and excludes workspace changes, private notes and retired
browser files. It writes `source-export.json` and `ultrakb/_build_info.json` with
the commit and its exact release tag or development version. In the exported directory, set
`SETUPTOOLS_SCM_PRETEND_VERSION` to the printed version, then install the desktop,
API and development extras explicitly:

```sh
python3 scripts/release_python.py uv sync --frozen --python 3.12.13 --extra desktop --extra api --extra dev
uv pip install --python .venv/bin/python -r packaging/desktop/build-requirements.txt
.venv/bin/python scripts/build_desktop.py
```

On Windows, use `.venv\Scripts\python.exe` instead of `.venv/bin/python`.
`build_desktop.py` checks the export's file inventory and installed package
version before freezing, and checks source files again afterwards. Source
changes or additional application files require a new committed export.

After freezing, run the inventory with that export's Python environment:

```sh
.venv/bin/python scripts/inventory_desktop.py --source . --output /path/to/new-inventory.json
```

The inventory verifies the Sidecar executable archives, embedded Python modules,
base library and collected files against their actual build inputs. It records
file hashes and primary Python, runtime, font and Debian package owners;
unmapped files or changed inputs fail the check. Nested native dependencies and
their source/licence materials still require a separate audit. On Windows the
freezer uses only its Python and Windows system directories in PATH, avoiding
accidental collection of DLLs from developer utilities.

`build_desktop.py` caches the pinned token vocabularies, verifies `libsqlite3 >= 3.51.3`,
and freezes the slim Sidecar `onedir` (excluding retired PySide6, `ultrakb/rendering/assets`,
and bundled private LibreOffice). The resulting `dist/UltraKBDaemon` directory contains:

- `UltraKBDaemon`: local FastAPI + SSE Python Sidecar launched by the Tauri v2 shell (`desktop-tauri/`).
- `UltraKBCLI`: existing Click commands.
- `UltraKBAPI`: independent REST service.

Keep the program directory together. Data and settings live in the configured
user profile and user-selected KB directories. Linux shares the embedded Python
payload between the three byte-identical entry points using hard links. `cp -a`
preserves these links when staging the Sidecar for Tauri.

```sh
packaging/desktop/dist/UltraKBDaemon/UltraKBDaemon --verify-sqlite
packaging/desktop/dist/UltraKBDaemon/UltraKBDaemon --help
packaging/desktop/dist/UltraKBDaemon/UltraKBCLI --help
```

The [desktop workflow](../../.github/workflows/desktop-build.yml) stages this
directory in `desktop-tauri/src-tauri/resources/sidecar` and builds the Tauri
installers. Linux bundles the AppImage in a second step with
`tauri.appimage.conf.json`. This puts the Sidecar in `usr/libexec/ultrakb/sidecar`
and keeps its private libraries outside `linuxdeploy`'s dependency scan.

## Delivery names and contents

The frozen runtime entry points are `UltraKBDaemon`, `UltraKBCLI` and `UltraKBAPI`,
with `.exe` on Windows.
Python imports and installed CLI commands use `ultrakb`. User configuration is in
`~/.config/ultrakb/`, and KB state is in `.ultrakb/`. See the
[name-switch guidance](../../README.md#名称切换与旧数据) before opening older data.

### Optional split delivery

A separate split delivery can include an assembled materials archive. After
inventory and material assembly, create one source/build archive and one
runtime archive per platform with the committed packaging tool:

```sh
.venv/bin/python scripts/package_desktop.py materials --source . \
  --materials /path/to/complete-distribution --output /path/to/delivery
.venv/bin/python scripts/package_desktop.py runtime --source . \
  --program packaging/desktop/dist/UltraKBDaemon --inventory /path/to/inventory.json \
  --materials /path/to/complete-distribution \
  --source-archive /path/to/delivery/UltraKB-VERSION-materials.zip \
  --output /path/to/delivery
```

Replace `VERSION` with the exported version. The names are
`UltraKB-VERSION-windows-x64.zip`, `UltraKB-VERSION-debian13.6-x64.tar.gz`,
and `UltraKB-VERSION-materials.zip`. Each runtime archive has one `UltraKB/`
directory. The tool rejects stale identities, changed input bytes and existing
output files, selects only inventoried program files, and rechecks every archive
member. Keep all three downloads and their checksums together in the delivery
location; do not duplicate the full source archive inside either runtime archive.

The runtime's `distribution/` contains full licenses, a notice and a schema-2
manifest identifying the separately provided source archive by name, size and
SHA256. The native About dialog and `/api/v1/distribution` display this reference
and serve only the actual bundled license/notice files. They do not advertise a
local download endpoint for the separate archive.

To install or serve all corresponding source materials, extract the materials
archive at the same location as the runtime archive, merging
`UltraKB/distribution/`. Its complete schema-1 manifest replaces the compact
manifest and enables the full material downloads. A source/wheel REST deployment
can instead set `ULTRAKB_DISTRIBUTION_DIR` to that extracted directory, with the
matching exported package containing `_build_info.json` installed. Private KB
routes remain independent of this public material endpoint.
