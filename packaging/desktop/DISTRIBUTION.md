# UltraKB source and distribution materials

The desktop release provides Tauri installers and portable bundles for Debian
13 (amd64 and arm64), Windows x64 and macOS arm64. Each ships the frozen Python
Sidecar. Separate packages contain the CLI, Sidecar and standalone REST service.
The release page includes per-platform `-source.zip` archives, build
receipts and `SHA256SUMS.txt`. See the [asset list](README.md).

Match the source archive to the commit, version and SHA-256 listed in the
installed distribution manifest and platform build receipt.

## Contents and license scope

The source archive contains the committed UltraKB application and vendored
SDKs, along with their lockfiles, build recipes and license files. The runtime
package includes a `distribution/` directory with `release.json`, the
original UltraKB license, available Python wheel license files and the
distribution notice.

The original OpenKB source remains Apache-2.0. The combined distribution that
includes PyMuPDF/MuPDF uses GNU Affero General Public License version 3.
The original third-party terms and file-level notices continue to apply.
[GNU AGPLv3](https://www.gnu.org/licenses/agpl-3.0.html)

| Component | Source and build references |
| --- | --- |
| Tauri v2 Rust host and plugins | `desktop-tauri/src-tauri/Cargo.lock` identifies the exact crates. |
| React 19, Markdown-it, KaTeX, Mermaid and Shiki | `desktop-tauri/pnpm-lock.yaml` identifies the exact packages. KaTeX font licenses are provided upstream. |
| Python Sidecar, vendored SDKs and native extensions | `uv.lock`, `vendor/`, `packaging/desktop/cpython-20260623.json` and the platform build receipt. |
| PyMuPDF and MuPDF | [PyMuPDF 1.27.2.3 source distribution](https://pypi.org/project/pymupdf/1.27.2.3/#files) and [MuPDF 1.27.2 source archive](https://mupdf.com/downloads/archive/mupdf-1.27.2-source.tar.gz). |
| Debian components | The [pinned Debian snapshot](https://snapshot.debian.org/archive/debian/20260901T000000Z/) supplies packages and source packages. `packaging/desktop/Dockerfile` records the snapshot used for builds. |
| System WebViews | WKWebView on macOS, WebView2 Evergreen on Windows and WebKitGTK 4.1 on Linux. |
| Microsoft Visual C++ runtime | The Windows build receipt records the redistributable files. [Microsoft redistribution terms](https://learn.microsoft.com/visualstudio/releases/2022/redistribution#visual-c-runtime-files) |

The **关于 UltraKB · 源码与许可** dialog in the sidebar shows the build version,
source commit and application source archive checksum. It displays the installed
license and notice and lets users download the bundled license ZIP. The Sidecar
and standalone REST service serve these installed files at
`/api/v1/distribution` without KB credentials.

## Rebuilding the application

Extract the source assets into one empty input directory, preserving paths.
`program-source/` is a clean Git-object export with `source-export.json` and
the matching `_build_info.json`. It contains no private configuration or KB.

Build on the supported target architecture. CI pins CPython 3.12.13, Rust
1.95.0, pnpm 10.33.0 and Node.js 22.23.5 on Windows and macOS. The Debian
Dockerfile pins the base images and Debian package snapshot, including Node.js.
Keep `uv.lock`, `pnpm-lock.yaml`, `Cargo.lock` and
`packaging/desktop/build-requirements.txt` with the matching source export.
Use the target's provenance records for the native Python runtime and libraries.

From `program-source/`, follow `packaging/desktop/README.md`. Set
`SETUPTOOLS_SCM_PRETEND_VERSION` to the exported version before installation.
On Debian:

```sh
uv sync --frozen --python 3.12.13 --extra desktop --extra api --extra dev
uv pip install --python .venv/bin/python -r packaging/desktop/build-requirements.txt
.venv/bin/python scripts/build_desktop.py
.venv/bin/python scripts/inventory_desktop.py --source . --output inventory.json
```

On Windows use `.venv\Scripts\python.exe`. Install the MSVC C++ build tools and
Windows SDK for the Rust MSVC target. Node.js and pnpm build the frontend.
The installed application renders it in the target's system WebView.

The source archives support modification and rebuilding. They do not promise
byte-for-byte reproduction of upstream wheels or signed executables. To make
application changes, create a new committed export and identity rather than
editing a verified export and retaining its original provenance.

## Rebuilding or replacing a bundled library

Use the exact version and origin from the platform build receipt or lockfile.
Check ABI compatibility with the platform's frozen Sidecar before upgrading a
library.

- Use the PyMuPDF sdist's `setup.py` with the recorded MuPDF source release.
  Preserve the original file-level license declarations.
- Rebuild the Tauri host and frontend with the locked Rust and npm dependencies.
- Obtain the matching `.dsc`, original source and Debian patch archives from
  the pinned snapshot. Use `dpkg-source -x package.dsc` and the package's
  `debian/rules` with its declared build dependencies.
- Use the upstream wheel build recipe for the specific target when rebuilding a
  Python native extension. Nested dependency versions can vary by platform.

No additional restriction is imposed on modifying or debugging the open-source
components to exercise their license rights. Independent proprietary runtime
terms are not replaced by this statement. Rebuild checks should cover the
affected library's operations and then the native acceptance runner.

## Optional split-delivery archive

The split-delivery assembly tool consumes a reviewed input plan with explicit
source, license, notice, component and build entries.
It refuses unresolved source/license entries, missing material kinds, unsafe
paths, duplicate archive paths, changed input bytes or an existing output
directory. It also requires the complete committed source export and rejects
case-insensitive path collisions between ZIP assets. It copies only named inputs, re-reads every archived member to
verify its hash, and creates `release.json` after all assets verify.

For reassembly, extract the independent materials ZIP. Its
`UltraKB/distribution/` contains all named ZIP assets, the notice and
`materials-plan.json`. Extract the inner ZIP assets into one empty input
directory, and copy the standalone notice to `NOTICE.distribution.txt` there.
Run the included assembly tool with the extracted plan and inputs:

```sh
python build/tools/assemble_distribution.py --plan materials-plan.json \
  --inputs /path/to/extracted-inputs --output /path/to/new-distribution
```

The script checks integrity and assembly completeness; the component review
supplies the substantive source/license mapping. Passing a hash check alone
does not establish that an arbitrary archive is corresponding source.

`components/COMPONENTS.json` uses paths relative to this merged input directory.
Historical provenance records preserve their original build-machine paths:
`packaging/desktop/build/source-cache/X` normally corresponds to `source-cache/X`.
Some evidence and notices were relocated into `components/` or `licenses/`.
For these, match the original record's SHA256 against `members[].sha256` in
`materials-plan.json`: `members[].path` is the exact extracted location and
the containing group's `name` is its download asset. This also locates readable
license copies through their conversion manifest. Provenance-only binary
downloads and rejected source candidates are intentionally not source inputs;
the component records explain those distinctions.

For a source/wheel REST deployment using this archive, install the matching
exported package and set `ULTRAKB_DISTRIBUTION_DIR` to its material directory.

## Publication

The desktop workflow verifies the tag, commit and artifact hashes before it
publishes the four-platform release. The public release page serves the
installers, source archives, build receipts and checksums.

## Acceptance record

Record each build's inventory, artifact checksums and native smoke results
against its exact commit.
