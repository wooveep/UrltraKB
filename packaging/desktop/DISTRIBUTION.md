# UltraKB source and distribution materials

The desktop release provides Tauri installers and portable bundles for Debian
13 (amd64 and arm64), Windows x64 and macOS arm64. Each ships the frozen Python
Sidecar. Separate packages contain the CLI, Sidecar and standalone REST service.
See the [asset list](README.md). `UltraKB-VERSION-materials.zip` supplies the
reviewed source, build and license materials for the release.

The program identity is the commit and version embedded in
`ultrakb/_build_info.json`, not a later materials-only checkout. Follow the
actual export identity and release manifests rather than historical examples.

## Contents and license scope

The material directory contains `release.json` and five kinds of materials:

- **source**: the exact exported UltraKB source, third-party source archives,
  original patches, and the source-package/build recipes identified by the
  component records. Original archives are retained with their hashes.
- **licenses**: a ZIP of complete licenses, copyright and NOTICE files, plus
  explicitly identified supplemental texts. Legacy encodings and RTF have
  identified UTF-8 reading copies; their unchanged originals and conversion
  records are retained in the component materials and source archives.
- **notice**: readable distribution terms and instructions for finding source.
- **components**: both actual program inventories and the mappings from their
  components to sources, licenses and supporting provenance records.
- **build**: this guide, the assembly input plan, build instructions and audit
  records. Optional upstream build/test inputs are distinguished from files
  actually present in a program.

The original OpenKB source remains Apache-2.0. The combined distribution that
includes PyMuPDF/MuPDF follows the approved AGPLv3 distribution arrangement.
Keep the original third-party terms and file-level notices alongside the
combined distribution's terms. The component records identify the licenses
and any exceptions that apply to each shipped file.

| Component | Build and provenance records |
| --- | --- |
| Tauri v2 Rust host and plugins | `desktop-tauri/src-tauri/Cargo.lock` and the target-specific Cargo dependency graph |
| React 19, Markdown-it, KaTeX, Mermaid and Shiki | `desktop-tauri/pnpm-lock.yaml`, frontend bundle inputs and upstream licenses. Record KaTeX font licenses separately from its code. |
| Python Sidecar, vendored SDKs, SQLite and native extensions | `uv.lock`, the pinned CPython build, the frozen file inventory, and the source and notice records for PyMuPDF/MuPDF and its bundled libraries |
| Microsoft Visual C++ runtime | The Windows Sidecar inventory records the exact file versions and hashes of the redistributable runtime libraries collected from the build host. [Microsoft redistribution terms](https://learn.microsoft.com/visualstudio/releases/2022/redistribution#visual-c-runtime-files) |
| System WebViews | WKWebView on macOS, WebView2 Evergreen on Windows, and WebKitGTK 4.1 on Linux. Record files actually included by the installer, including the Windows WebView2 bootstrapper and libraries carried by the AppImage. |
| Optional parsers | Record separately installed OCR and LibreOffice packages separately from the default Sidecar. |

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

Start with the component's exact source record and its included upstream
build scripts. Do not substitute a similarly numbered library or a host
library without checking ABI compatibility.

- PyMuPDF's fixed source and `setup.py` accompany the full MuPDF source release,
  including its third-party tree. Preserve the original GPL/AGPL file-level
  declarations and build against the recorded MuPDF version.
- Rebuild the Tauri host using the locked crates. Include source and license
  records for the Rust dependencies and the JavaScript packages used by the
  shipped bundle, including scripts and assets needed to rebuild it.
- Debian libraries include their matching `.dsc`, original source and Debian
  patch archives. Use `dpkg-source -x package.dsc` and that package's
  `debian/rules` with its declared build dependencies.
- The separately shipped CentOS Fortran and Quadmath libraries include their
  complete signed source RPMs. Extract them with `rpm2cpio`/`cpio` (or the
  included extraction helper); the `.spec` identifies the exact patches,
  source inputs and build/install commands. The wheel repair transformations
  are recorded separately from source changes.
- Rust extension sources retain their Cargo locks; the included crate
  archives cover those locks. The normal/build target graphs distinguish
  runtime dependencies from optional, test and other-platform candidates.
- For Python native extensions, use the platform-specific mapping and wheel
  build scripts. In particular, Windows and Linux lxml and CPython builds do
  not have identical nested dependency versions.

No additional restriction is imposed on modifying or debugging the open-source
components to exercise their license rights. Independent proprietary runtime
terms are not replaced by this statement. Rebuild checks should cover the
affected library's operations and then the native acceptance runner.

## Assembling and verifying materials

The included `build/tools/assemble_distribution.py` consumes an explicit reviewed input plan.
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

The runtime package has a compact `distribution/` directory with the original
UltraKB license, available Python wheel license files and the distribution
notice. The **关于 UltraKB · 源码与许可** dialog in the sidebar shows the matching
build version, source commit and checksums, displays bundled text files and
offers the bundled license ZIP for download. Published versions link to the
release page with the complete materials archive. The Sidecar and standalone
REST service expose the locally installed verified material files at
`/api/v1/distribution`, including to users who lack KB credentials. For a
source/wheel REST deployment, install the matching exported package and set
`ULTRAKB_DISTRIBUTION_DIR` to the complete material directory.

## Publication

Assemble the reviewed materials for the release version and exact commit.
Attach `UltraKB-VERSION-materials.zip` to the draft GitHub Release for the tag.
The desktop workflow verifies the manifest identity and member checksums before
it publishes the draft. Verify that the same public release page serves the
installers, source assets, build records and checksums. [GNU AGPLv3](https://www.gnu.org/licenses/agpl-3.0.html)

## Acceptance record

Record each build's inventory, runtime/archive checks and material checks against
its exact commit. Historical clean-system acceptance is not automatically
acceptance of a newer build. Packaging and local delivery do not publish a release.
