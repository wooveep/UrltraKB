# PDF recognition: development evidence for #165

Date: 2026-10-26. Scope: [#165](https://github.com/wooveep/UrltraKB/issues/165),
P0–P9 ([#166](https://github.com/wooveep/UrltraKB/issues/166)–[#176](https://github.com/wooveep/UrltraKB/issues/176)).
The machine-readable companion is [issue-165-development.json](issue-165-development.json).

The user authorized offline development and explicitly deferred real OCR and
vision services. CPU inference below used the actual installed engine. Cloud
jobs and vision transport tests used loopback HTTP servers and the actual locked
SDK. Those tests establish application behavior and request transmission, not
production service compatibility, recognition quality, cost or throughput.
**P9 and the parent issue remain incomplete.** No issue was closed or target
OCR/vision service invoked as part of this development run.

## Reproducible source and dependencies

The starting branch was `dev-1.2.0`, HEAD
`1a53e1e0118f7974a09dccdd555e85005e6a6adc`. The implementation is committed on that
branch. The commit containing this report is the source identity; do not use the
remaining dirty worktree as a release snapshot. Thirty-two pre-existing modified
or untracked files were captured separately. Unrelated physical-navigation code,
tests and evidence were excluded from the implementation commit. Twenty-five
original changes remain in the worktree; seven overlapping dependency-version
and metadata files now match the newer pins required by this implementation.
Their original snapshots remain in the captured baseline; no unrelated navigation
implementation was absorbed. The captured tracked baseline patch SHA-256 was
`d1a4323e181a5612caf520522c31644ae4a31cd3c3cf53d5928d4212fa5c6c79`.

The pre-implementation smoke covered 30 catalog, execution and ingestion tests;
those tests, Ruff and mypy (571 modules) passed. A full pristine baseline run was
not performed; the preserved pre-existing changes are outside this commit.

Supported native predecessor: format 2, schema 39, writer 1. The explicit upgrade
produces schema 40, writer 2 and the `pdf-recognition-v1` capability. Ordinary open
never upgrades. Historical source, processing and publication identities remain
unchanged. v1 and JSON catalogs are outside this upgrade.

Main HTTP dependency: `httpx==0.28.1`. Vendored LiteLLM local `.4` preserves image
messages in its DeepSeek adapter; loopback capture reproduced the previous image
flattening and verified the fix. ChatIndex `.4`, ConDB `.8` and PageIndex `.19`
propagate that SDK pin. PageIndex `.19` in this commit adds no navigation change.
Vendor provenance and the source archives are checked independently of the dirty
worktree.

## Delivered implementation and remaining acceptance

| Step | Development delivered | Acceptance status |
| --- | --- | --- |
| P0 / #166 | Fixed baseline, readable synthetic corpus and separate truth, loopback jobs/SDK fixtures, process exit barriers, evidence map | Independent structure/quality corpus and target probes insufficient |
| P1 / #167 | Native SQLite/CAS facts, fixed manifests, atomic request/target binding, writer protection, backup/restore generation and visibility | Offline behavior passed |
| P2 / #168 | Independently captured main/OCR/vision bindings, paired keys, shared quotas/deadlines, explicit idempotent new rounds and exact technical resume | Offline behavior passed; target connection acceptance insufficient |
| P3 / #169 | Physical-page inventory, original-only classification, reliable/pixel-verified native reuse, necessary body gate and positive no-body proof | Offline behavior passed; independent threshold calibration insufficient |
| P4-L / #170 | Hash-locked isolated CPU runtime, explicit install/import/export/self-check, supervised workers and OS-owned device slot | Debian amd64 source CPU proof passed; remaining platform/scale/quality matrix insufficient |
| P4-C / #171 | Single-image jobs protocol, durable POST intent, known-job recovery, bounded GET retries, response/asset capture and content cache | Loopback protocol passed; real Paddle deployment insufficient |
| P5 / #172 | Image-only vision role, independent configuration, provenance, shared content cache and historical text counterevidence | Actual SDK loopback pixels passed; real model capability/quality insufficient |
| P6 / #173 | One frozen result feeds retained processing, indexing/compilation gates, reader and typed source evidence; historical versions stay fixed | Offline application/evidence behavior passed; full real-model short/long chain insufficient |
| P7 / #174 | Shared CLI/HTTP/runtime use cases, fixed continue previews and seven-step optional creation setup | Offline three-entry and Qt tests passed; native interactive desktop acceptance insufficient |
| P8 / #175 | Crash/checkpoint recovery, response-loss replay, scope ownership, batch visibility, settings/backup and compatibility regressions | Automated offline evidence recorded below |
| P9 / #176 | Reproducible CPU verification script, machine report, explicit platform/quality/scale limits | **Insufficient; not closed** |

## Requirement-to-evidence map

“Passed” here applies to the described offline behavior. It does not promote the
real-service A1–A11 acceptance to passed.

| Requirement | Concrete observation and regression evidence | Offline status |
| --- | --- | --- |
| R01 | One RapidOCR/ORT profile; local failure never selects cloud; OCR and vision settings independent. `test_recognition_local_cpu.py`, `test_recognition_settings.py` | Passed |
| R02 | Native body survives disabled/unready vision; verified page OCR is reused only for an image proven to cover that same body. `test_recognition_gates.py`, `test_pdf_recognition_vision.py` | Passed |
| R03 | Native, mixed, scan, numbered/long/two-line covers and good/bad/shifted hidden layers tested. Freeze failure and continuation cannot rewrite original classification. `test_recognition_gates.py` | Passed |
| R04 | A real 300-page raster inventory with 297 accepted fixture OCR pages and 3 failed pages remains paused; indexing/compilation do not start. Active batch results stay busy. `test_pdf_recognition_completeness.py`, `test_recognition_batch.py` | Passed |
| R05 | Mixed documents retain usable native body with explicit local gaps; description gaps remain independent. `test_recognition_gates.py`, `test_pdf_recognition_workflow.py` | Passed |
| R06 | Blank originals are retained without empty knowledge. Concrete wordless observations require exact scope coverage. Partial text defeats a contradictory wordless description, including cached descriptions in later OCR-off rounds. `test_pdf_recognition_vision.py`, `test_recognition_evidence_types.py` | Passed |
| R07 | Actual transmitted image pixels and image-internal transcription exclude host filename/prose; content is rebound to each occurrence. Active-scope new caches remain private, while durable native CAS receipts preserve previously public content. `test_pdf_recognition_vision.py`, `test_recognition_recovery.py` | Passed |
| R08 | Original page checks, page-level fallback, precise decimal lexemes, non-JSON retry capture, assets and table/image occurrences are retained. `test_pdf_recognition_cloud.py`, `test_recognition_evidence_types.py` | Passed |
| R09 | Gap completion, local reparse and downstream-only actions preserve their fixed targets. Lost target/outcome acknowledgements reuse the target. Published-outcome recovery verifies native execution receipts; an external same-target publication is rejected. Public manifest and processing receipts are distinct, so a historical manifest cannot expose a later private processing. `test_recognition_continue.py`, `test_pdf_recognition_workflow.py` | Passed |
| R10 | Known jobs query their original endpoint, unknown POST stays unknown across five rounds, download retry does not upload again. Local execution records its process lifecycle. `test_pdf_recognition_cloud.py`, `test_recognition_local_cpu.py` | Passed |
| R11 | Paired endpoint/key changes and captured config snapshots are checked; secret values do not enter result/cache identity. `test_recognition_settings.py`, `test_recognition_entrypoints.py` | Passed |
| R12 | One native budget/deadline spans pages and batch workers; cancellation prevents acceptance, expiry before optional vision still freezes successful OCR, technical retry preserves spend, and explicit user rounds have an idempotent budget. `test_recognition_continue.py`, `test_recognition_recovery.py`, `test_recognition_batch.py` | Passed |
| R13 | Hard process exit leaves a usable checkpoint; restart reconciliation performs no inference/network/install. OS controller leases cover execution admission through cleanup; exact immutable round/execution bindings recover death before scope creation and after scope closure without resetting spend. `test_recognition_recovery.py`, `test_recognition_local_cpu.py` | Passed |
| R14 | CLI, authenticated HTTP and desktop workers use shared application operations. Main roles reject pixels before HTTP; only the vision role sends them. `test_recognition_entrypoints.py`, `test_recognition_batch.py`, `test_pdf_recognition_vision.py` | Passed |
| R15 | Main/OCR/vision can each be skipped; all-skipped creation makes an empty KB without keys, installation, probes or global changes. Real Qt subprocess checks cover scale 1 and 1.25. `test_recognition_entrypoints.py`, `test_setup_wizard.py` | Passed |

## Actual CPU proof and platform limits

The single profile is `rapidocr-3.4.0-ppocrv4-cpu-v1`: RapidOCR 3.4.0, ONNX Runtime
1.23.2, PP-OCRv4 Det/Cls/Rec plus dictionary, a private standalone CPython 3.12.13
standard library and bundled Source Han Sans font. The universal requirements
lock and model/font digests are checked in. The installed inventory includes
7,330 files and bundled license metadata. RapidOCR/model assets are Apache-2.0,
ORT is MIT, and the font is SIL OFL 1.1; transitive packages retain their licenses.

A fully offline install → export → import → actual self-check round trip passed
in 22.99 seconds. The exported same-platform package SHA-256 is
`e9661701a9495769508f17ded529b7efbffbb0501da33b8e6823b6fbe1746529`.
The imported engine read `UltraKB CPU 42`; the self-check took 2.01 seconds.
This package is a local verification artifact, not a published release asset.

Two separate two-page documents exercised calibration and acceptance facts in
English and Chinese. All four actual OCR outputs matched their prewritten truth
after removing whitespace. Exact byte text equality did not hold for three pages
because of line wrapping. Each document completed recognition in about 3 seconds;
per-worker observed peak RSS was 301,632–347,804 KiB. Each worker's engine
initialization was about 0.5 seconds. These observations do not establish ordinary
CER/WER thresholds, a warm-worker throughput claim or an independent quality pass.
The raw values, truth, source/image hashes and frozen limits are in the JSON report.

| Distribution target | Source CPU evidence | Frozen app / native desktop evidence |
| --- | --- | --- |
| Debian amd64 / Python 3.12.13 | Actual offline install, import/export, self-check and four readable pages passed | Recorded separately in JSON; full interactive acceptance remains insufficient |
| Debian arm64 | Insufficient | Insufficient |
| Windows x64 | Insufficient; launcher source is present, OS process ownership still needs native verification | Insufficient |
| macOS arm64 | Insufficient; native supervisor/wheel/runtime proof still needed | Insufficient |

A minimal Linux program frozen with PyInstaller 6.22.2 invoked the production
`LocalOCR` adapter, its bundled worker source and the imported private runtime.
Its actual self-check passed in 1.66 seconds and read `UltraKB CPU 42`. The probe
includes the same worker/data resources as the desktop packaging change. It does
not validate the complete desktop distribution or replace native interactive QA.

A network-disabled shared application proof also imported a real raster scan
through the installed CPU adapter and read its fixed processing target through
`read_document_source`. The original PDF bytes were unchanged, its pressure and
negation were readable, and the unverified main connection retained the result
as `awaiting_model_configuration` with zero model sends. This one-page proof took
2.67 seconds using the final exported source; it does not claim a completed model
compilation/publication chain.

The CPU verification entry point is `scripts/verify_pdf_recognition_cpu.py`.
The source corpus generator and truth are in `tests/recognition_fixtures.py`.
Calibration and acceptance use different facts; generated binaries are excluded
from Git. The corpus does not yet constitute independent table/formula/multicolumn,
screenshot, unreadable-scan or broad hidden-layer quality acceptance.

## Automated verification

Run with the locked dev/API/desktop environment. `pytest` rejects real-model
fixtures and non-loopback traffic by default. Explicit CPU smoke runs above used
only installed local files. No service credentials or signed URLs are included in
this evidence.

- Boundary regressions: 56 passed, 3 live tests deselected; includes native runtime
  workers, real loopback HTTP, recovery, visibility, evidence reading and setup.
- Historical counterevidence/cloud/gate follow-up: 28 passed.
- Final deadline/cache-ownership follow-up: 16 passed, including private newly
  recovered checkpoints and no optional vision dispatch after expiry.
- Final controller/recovery regressions: 49 passed. Includes actual process exit
  before scope creation and after scope closure, a public two-controller race,
  scope-reopen mutual exclusion, durable public cache history and distinct
  processing visibility.
- Compatibility follow-ups: 37 restore/deck/gate cases, 39 generator/replacement/
  retirement cases, and 6 configuration/setup cases passed after the first broad
  run exposed integration regressions.
- Clean source snapshot vendor/application check: 29 passed with imports from the
  exported tree, excluding pre-existing worktree changes.
- Working-tree full offline suite: 3,942 passed, 17 skipped, 561 live tests
  deselected. This run includes the preserved unrelated changes and predates the
  final controller/visibility delta; its result alone is not a clean release test.
- Independent source archive full suite at `f085e5f`: 3,911 passed, 20 skipped,
  561 live tests deselected, with four missing-build-prerequisite failures
  detailed below. All four failed cases passed after verified prerequisites were
  supplied. Final exported-source delta validation is recorded in JSON.
- Final source archive at `da848b0`: 130 passed, 1 skipped. Includes every
  recognition test, model execution, catalog/configuration/maintenance, process
  publication recovery, the four prerequisite-dependent cases, application
  boundaries and module sizes; native coverage was 11/11 for this selection.
- `ruff check .`: passed. `ruff format --check .`: passed (1,207 files at the final run).
  `mypy ultrakb`: passed (622 modules at the final run).
- Independent spec and repository-standards reviews completed against the fixed
  opening HEAD; all actionable findings were fixed and rechecked. No unresolved
  actionable finding remained in the final reviewed implementation at `da848b0`.
  Final edits after that snapshot only update this evidence and its JSON companion.
- Full suite and final review results are recorded in the JSON companion. Earlier
  failing runs are diagnostic history and are not acceptance results.

| Repository standards review | Originating-spec review |
| --- | --- |
| No unresolved actionable finding after recheck | No unresolved actionable finding after recheck |

Clean-source desktop tests require the existing generated rendering resources.
The exported source initially omitted that ignored build directory; its clipboard
test therefore failed. After verifying all 2,735 resource digests and their tracked
package/renderer inputs and supplying that build prerequisite, the native test
passed. This was test-environment preparation, with no application-code change.
Three Office conversion tests likewise needed the existing ignored private Office
runtime. The pinned 26.2.6.3 distribution's 14,029 file digests were validated before
supplying it to the clean test environment; their rerun is recorded in JSON.

## Open gates and controlled next acceptance

G1 has positive Debian amd64 installed-engine evidence. G2 has actual locked-SDK
loopback image transmission, but target OCR/vision probes were explicitly deferred.
G3 has offline fixed-input consumer evidence; the actual short/long production
model chain remains insufficient. **G4 is not passed.**

| Acceptance group | Current conclusion |
| --- | --- |
| A1 classification; A5 pause/original; A6 cache/history | Offline behavior passed; independent real-service acceptance insufficient |
| A2 body/structure; A3 isolated observations; A4 page/assets | Protocol/evidence behavior passed; actual target output quality insufficient |
| A7 jobs recovery; A8 paired settings; A9 budget/stop/batch | Offline behavior passed; production deployment acceptance insufficient |
| A10 three-entry / native desktop | Shared entrypoints and offscreen Qt behavior passed; actual desktop interaction insufficient |
| A11 scale and full chain | Insufficient: no actual online 8→32→128→500-page run; local proof is two physical pages per document |

Development defaults in [default-limits.md](../default-limits.md) are conservative
bounds, **not calibrated acceptance parameters**. Before target acceptance, fix
an authorized material set, endpoint/deployment, limits, time/call/fee ceilings and
concurrency. Calibrate only on the calibration set; freeze code, artifacts, inputs,
truth and parameters; then run an independent set. Verify critical numbers, units,
negations, codes, table relationships, formulas, image relationships and original
page/image provenance individually. A missing positive fact or any critical error
fails the relevant case. Increase actual document size only after each preceding
stage passes. A loopback fixture or cache hit never substitutes for target
throughput. None of these remaining steps is implied to be authorized by this run.
