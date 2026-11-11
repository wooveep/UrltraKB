# PDF recognition: development evidence for #165

Current acceptance scope, revised by the maintainer on 2026-11-11: verify optional
OCR/vision integration and the complete application chain. CPU recognition
accuracy, case/spacing differences and batch padding diagnosis no longer block
this delivery. See the [business-chain verification](issue-165-business-chain.md).
The measurements and quality verdicts below remain historical evidence under the
earlier acceptance scope; they are not rewritten as quality passes.

Date: 2026-10-26; desktop and bounded CPU diagnostic follow-up: 2026-10-27.
Scope: [#165](https://github.com/wooveep/UrltraKB/issues/165),
P0–P9 ([#166](https://github.com/wooveep/UrltraKB/issues/166)–[#176](https://github.com/wooveep/UrltraKB/issues/176)).
The machine-readable companion is [issue-165-development.json](issue-165-development.json).
Latest P7 diagnostics and separate complete-run outcomes: [read-only diagnosis evidence](issue-165-recognition-diagnostics.json).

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
branch as `7ab3cbde102d28c7f56669d5cf4c7f953512c8ce`. The corpus and blank-page
follow-up described below was reviewed from the fixed source snapshot
`828504a1540fd634816275016ba49d0508016aee`, whose parent is that implementation
commit. The complete suite used its predecessor snapshot `f534edc`; the later
affine-proof and test delta was checked separately. That correction is committed as `e6cfe682308206fdda663ff5311d1d18d55cc723`.
The later text calibration below used a clean export of that exact commit and
changed no product code. The desktop pause/action follow-up used the separately
reviewed source snapshot `526b50742a49e0c0e797f577338afa174f4fa3d0`, archive
SHA-256 `690684b6543300b84f5eb34827ab4791b1bafe73b00ea8d0c624e1e593506672`;
its source and all four vendored SDK imports were verified before execution.
The complete Linux desktop was subsequently frozen from `b3d3b63f` and observed
through external native input. A real HTTP response omission found in that
artifact was corrected at the reviewed source snapshot
`c9cff56cd23de526b3f7828f92b908fac373c782`. Its official source archive SHA-256 is
`0de391ea22d1e40c402423c384e386278a7e3d6bde5cbd153392bf4e80f517a4`.
The rebuilt HTTP seam and earlier GUI flow have separate artifact identities in
the [frozen Debian evidence](issue-165-frozen-debian.json).
Do not use the remaining dirty worktree as a release snapshot. Thirty-two pre-existing modified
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
| P0 / #166 | Fixed baseline; 36 synthetic PDFs / 62 physical pages with separate truth and PDF/PNG hashes; loopback jobs/SDK fixtures, process exit barriers, evidence map | Independent structure/quality acceptance and target probes insufficient |
| P1 / #167 | Native SQLite/CAS facts, fixed manifests, atomic request/target binding, writer protection, backup/restore generation and visibility | Offline behavior passed |
| P2 / #168 | Independently captured main/OCR/vision bindings, paired keys, shared quotas/deadlines, explicit idempotent new rounds and exact technical resume | Offline behavior passed; target connection acceptance insufficient |
| P3 / #169 | Physical-page inventory, original-only classification, reliable/pixel-verified native reuse, necessary body gate and positive no-body proof | Offline behavior passed; independent threshold calibration insufficient |
| P4-L / #170 | Hash-locked isolated CPU runtime, explicit install/import/export/self-check, supervised workers and OS-owned device slot | Debian amd64 source CPU proof passed; remaining platform/scale/quality matrix insufficient |
| P4-C / #171 | Single-image jobs protocol, durable POST intent, known-job recovery, bounded GET retries, response/asset capture and content cache | Loopback protocol passed; real Paddle deployment insufficient |
| P5 / #172 | Image-only vision role, independent configuration, provenance, shared content cache and historical text counterevidence | Actual SDK loopback pixels passed; real model capability/quality insufficient |
| P6 / #173 | One frozen result feeds retained processing, indexing/compilation gates, reader and typed source evidence; historical versions stay fixed | Offline application/evidence behavior passed; full real-model short/long chain insufficient |
| P7 / #174 | Shared CLI/HTTP/runtime use cases, fixed continue previews, readonly operation/run/budget/target diagnostics and seven-step optional creation setup | Offline three-entry and bounded frozen Debian skip/pause/reprocess flow passed; remaining native flows and platform acceptance insufficient |
| P8 / #175 | Crash/checkpoint recovery, response-loss replay, scope ownership, batch visibility, settings/backup and compatibility regressions | Automated offline evidence recorded below |
| P9 / #176 | Reproducible CPU verification, complete four-entry local Linux build, native pause flow and actual TCP reading evidence; explicit quality/scale/platform limits | **Insufficient; not closed** |

## Requirement-to-evidence map

“Passed” here applies to the described offline behavior. It does not promote the
real-service A1–A11 acceptance to passed.

| Requirement | Concrete observation and regression evidence | Offline status |
| --- | --- | --- |
| R01 | One RapidOCR/ORT profile; local failure never selects cloud; OCR and vision settings independent. `test_recognition_local_cpu.py`, `test_recognition_settings.py` | Passed |
| R02 | Native body survives disabled/unready vision; verified page OCR is reused only for an image proven to cover that same body. `test_recognition_gates.py`, `test_pdf_recognition_vision.py` | Passed |
| R03 | Native, mixed, scan, numbered/long/two-line covers and good/bad/shifted hidden layers tested. Freeze failure and continuation cannot rewrite original classification. `test_recognition_gates.py` | Passed |
| R04 | A real 300-page raster inventory with 297 accepted fixture OCR pages and 3 failed pages remains paused; indexing/compilation do not start. An unreadable pale tail after a successful scan page cannot be waived as blank. Active batch results stay busy. `test_pdf_recognition_completeness.py`, `test_recognition_gates.py`, `test_recognition_batch.py` | Passed |
| R05 | Mixed documents retain usable native body with explicit local gaps; description gaps remain independent. `test_recognition_gates.py`, `test_pdf_recognition_workflow.py` | Passed |
| R06 | Blank originals are retained without empty knowledge. Low ink is only a candidate; no-body proof requires exact white RGB pixels without lost original marks. Concrete wordless observations require exact scope coverage. Partial text defeats a contradictory wordless description, including cached descriptions in later OCR-off rounds. `test_recognition_gates.py`, `test_pdf_recognition_vision.py`, `test_recognition_evidence_types.py` | Passed |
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
| Debian amd64 / Python 3.12.13 | Actual offline install, import/export, self-check and four readable pages passed | Actual four-entry build and bounded native skip/import/pause/reprocess passed; remaining flows, clean installation and release acceptance insufficient |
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
The source corpus generator and truth are in `tests/recognition_fixtures.py` and
`tests/recognition_layout_fixtures.py`. Calibration and acceptance use different
facts; generated binaries are excluded from Git. The default mode retains the
ordinary English/Chinese proof above. `--layouts` freezes the full synthetic
corpus before running ten one-page layout cases, with network access denied in
both the parent and isolated workers. It permits at most ten CPU OCR calls,
zero vision calls and 300 seconds; it does not install or download a profile.

## Fixed offline layout corpus and blank-page correction

The expanded corpus contains 36 PDFs / 62 physical pages across two splits.
It includes native, scan and mixed documents, covers, correct/bad/shifted hidden
text, wordless diagrams, tables, formulas, columns, synthetic UI rasters and
unreadable scans. The schema-2 manifest records literal truth, every original PDF
and rendered PNG hash, dimensions, byte counts and generator hashes. The full
[frozen machine manifest](issue-165-corpus.json) is checked in byte for byte; its SHA-256
is `76a2eedd0885a13614d87915ce5f7a7e09c263fe69c65843a08b99d7b94a6bcd`.

The first frozen run exposed a product defect: 9/10 layout cases passed, but the
acceptance unreadable scan was incorrectly treated as blank because its gray
pixels were all at least 240. A public-boundary regression demonstrated that
placing it after a successfully recognized page incorrectly let the whole scan
proceed. The original input and failed report were preserved. No contrast,
answer, model or OCR setting was changed to make this case pass.

Blank candidates now need positive absence evidence: exact white RGB pixels,
no original image downsampling in any direction and no non-white vector marks.
A second review found that comparing image edge lengths alone missed shear:
an original black pixel disappeared and a successful scan with that tail was
incorrectly released. The correction checks the full source-pixel to render-pixel
Gram matrix, including both dimensions and their cross term. The same original
PDF now retains the tail as necessary and pauses the complete scan. Reduced renders,
faint colored marks and small marks cannot waive necessary body recognition.
This is conservative: a high-resolution white scan may remain unverified when
the captured render cannot prove that original detail was preserved.

After that correction, the same frozen inputs passed all ten behavior checks in
16.77 seconds using the actual installed CPU engine. Each captured observation
was bound to the exact recognition input image digest. The raw texts, line
coordinates, engine scores, timing, worker memory and frozen limits are retained
in the local report; their summary and artifact hashes are in the JSON companion.

| Layout, both splits | Actual CPU observation | Behavior result |
| --- | --- | --- |
| Table, formula, columns | Candidate text and original assets retained; structural verification unavailable | Six cases paused with required structure gaps |
| Synthetic UI raster | All twelve prewritten critical facts present, including numbers, units, codes and negation | Two cases ready |
| Unreadable scan | Empty OCR did not establish no-body | Two cases paused with required unverified gaps |

Seven installed-engine tests plus nineteen ordinary gate tests passed together.
Four new gate regressions first failed against the previous behavior, then passed
with the correction; both a sheared single page and a sheared tail have additional
public-boundary regressions. Both independent review axes closed the shear finding
against `828504a`. The UI rasters are synthetic fixtures, not captured desktop
interaction. These observations do not establish independently calibrated quality,
table/formula relationships, broad hidden-layer quality or document-scale
throughput. Those acceptance gates remain insufficient.

## Eight-page local text calibration: failed, independent set not run

A separate bounded experiment froze two synthetic eight-page raster documents
before inference: four English and four Chinese paragraphs per split, with
different literal topics, fonts and positions between calibration and independent
acceptance. Neither PDF has extractable native text. The
[complete evidence bundle](issue-165-text-cpu.json) retains literal truth, original
PDF/PNG hashes, exact generator and observer sources, limits, raw outputs, line
coordinates, scores and native database/CAS bindings. The source was the clean
`e6cfe682` export and the installed CPU profile was unchanged.

Before any OCR, pure scoring reviews rejected three observer drafts that could
hide numeric/code prefixes, missed negation or decimal changes. Those drafts and
their rejection records remain in the bundle. Literal text and every PDF/PNG byte
stayed unchanged; only pre-inference assertions and rubric metadata changed.
The executed fourth freeze requires exact source-page bindings, all fact spans,
ordered numeric/code/negation inventories and whole-page lexical equality. Its
additional ten negative scoring checks passed before inference. The documented
5-gram and visible-ink overlap checks describe this small split; they do not prove
broad semantic independence or representative production coverage.

The preregistered calibration limits were per-page whitespace-normalized CER
at most 1.5%, English WER at most 3%, and all critical checks passed. Ordinary
acceptance thresholds would be derived only from successful calibration and
written before independent inference. These are experiment-specific criteria,
not new calibrated product defaults or numerical thresholds prescribed by #132.

All eight calibration pages completed actual CPU recognition with eight distinct
workers. The runtime gate returned `ready`, all normalized character error rates
were zero, and every declared critical fact span and whole-page lexical comparison
matched. The first English page nevertheless had WER **5/27 = 18.52%**, above the
3% limit. Its original final line was `thelockedbarrier.ReferenceNW61.`; the
missing spaces are already present in RapidOCR's raw output and were preserved by
the adapter. `NW61` retains its correct characters, but the conservative code
inventory additionally failed because it lacks a word boundary after `Reference`.
This evidence does not show a wrong number, changed code character or lost negation.
The line confidence was 0.98712; that score does not prove word boundaries correct.

**Calibration failed.** No ordinary thresholds were frozen, no independent
acceptance OCR ran, and no 32-page expansion followed. Inputs, truth, model,
rendering and scoring rules were not retuned after seeing the output. This is an
eight-page execution observation, not a passed quality or scale stage. The runtime
`ready` gate cannot substitute for external quality acceptance under the
[#132 decision](https://github.com/wooveep/UrltraKB/issues/132#issuecomment-6073901747).

The full experiment took 13.55 seconds with zero network attempts and zero target
OCR, vision or main-model calls. The native ledger confirms eight verified local
attempts, eight checkpoints, quota usage 8/8, no cache reuse and no cloud jobs,
model-budget spend or publications. Worker-reported peak RSS ranged from
306,668 to 351,796 KiB. Persistent KB storage after reading was 10,590,664 bytes;
that is a snapshot, not a complete disk peak. The observer sampled only its
configured temporary directory and did not record the original private staging
base, so **temporary disk peak evidence is insufficient**. A later import-only
diagnostic cannot reconstruct that startup state. The failed calibration does
not establish native desktop behavior, table/formula quality, target-service
compatibility, a completed compiler/reader chain or broad throughput.

Both review axes independently verified the actual outputs, page/CAS bindings,
WER calculation, unchanged inputs and stopped state without additional inference.
This follow-up changes evidence only; the software tests recorded below apply to
the unchanged product source and were not rerun solely for the report update.

A later, separately frozen diagnostic used only the already-failed first image
and allowed two local CPU invocations within 120 seconds. Both requested upstream
word boxes; the first reproduced the original production text exactly, and the
second changed only the recognition batch parameter from the pinned default 6 to
1. Both failed the unchanged 3% WER assertion with the same **5/27** result. Their
last-line word groups were respectively `thelockedbarrier.Reference | N | W61.`
and `thelocked | barrier.Reference | N | W61.`. These groups retain fused words
and split the code, so inserting spaces at every group boundary would not
establish a correct transcription. The candidate's last-line confidence increased to
0.98894 while its word-boundary errors remained.

The diagnostic is archived in the same machine bundle with its frozen plan,
exact worker/driver sources, raw word boxes, output hashes and two completed
attempts. It used a standalone diagnostic worker derived from the production worker at
`56fde619`, whose product code is unchanged from `e6cfe682`; neither the product
nor the installed profile was modified. It used zero cloud/vision/main-model
calls and never ran OCR on the independent set.
These two observations rule out the tested proposals as a sufficient correction
for this image; they do not establish the general root cause or rule out other
configurations. The failed calibration, original calibration criteria, unopened independent
set and unexpanded scale remain unchanged.

A subsequent two-call diagnostic at the unchanged CPU worker source in
`526b5074` compared the same original image with only a 15% white top/bottom
margin added inside recognition-crop normalization. The baseline reproduced
**5/27** WER. The padded candidate restored the missing spaces and reached zero
case-folded WER, but changed the critical code **`NW61` to `Nw61`**. Its prewritten
whole-literal check therefore failed. This candidate was not adopted; low ordinary
error cannot offset a critical-code error.

Both variants recorded identical original crop hashes and detector polygons.
The final-line CTC trace had zero winning space tokens at baseline and four with
padding, locating this particular difference before output joining. That
observation shows sensitivity to crop normalization for this image, not a safe
general correction. The complete plan, instrumented worker, decoder traces,
raw outputs, scoring source and stopped journal are archived in the same text
bundle. An unexecuted preflight draft is retained separately; attempted-event
counters and explicit PNG pixel bounds were added before the first inference,
without changing the materials, candidate margin, criteria or two-call cap.

The two distinct workers completed in 2.87 seconds of summed invocation time,
reported 348,632 and 351,632 KiB peak RSS, and recorded no blocked network or
spawn events. Models, installed profile, product code and original calibration
criteria stayed unchanged. The independent set and scale expansion remain
unexecuted; complete disk-peak and end-to-end throughput evidence are still
insufficient.

## Native X11 source desktop: skip and paused reading

On 2026-10-27, a separate clean source export at `526b5074` exercised the
Debian amd64 desktop using Qt 6.11.2's native `xcb` backend on a private Xvfb
display. The [desktop evidence bundle](issue-165-desktop-x11.json) retains the
frozen plans, exact observers, eight setup/pause histories and three continuation
histories, raw results, native-ledger audit, input PDF and thirteen before/after
screenshots. Before actions, this final run verified the actual UltraKB,
PageIndex, ChatIndex, ConDB and LiteLLM imports inside the exact source export.
This is an
offline source application observation, not frozen-release or complete platform
acceptance.

Actual mouse clicks skipped the main, OCR and vision roles independently,
confirmed the local target and created an empty KB. The OCR/vision controls
remained off with empty keys. Global role defaults stayed unchanged; only the
normal `default_kb` and `known_kbs` registry entries changed to register the new
target. A real Qt file selector then submitted the unchanged synthetic one-page
raster PDF whose SHA-256 is
`91905c3522e16553b1f23562c9420c0f189eeef36a6fb8401bb23a2be53de708`.

The pre-fix native import correctly stopped at `paused_required_body_gap`, but
the document row labelled it **处理失败** and the reader showed only the internal
`retained_without_knowledge` state. Clicking the actual **阅读** button did open
the retained reader; an earlier synthetic double-click timeout did not prove
reading was blocked. The corrected inventory now preserves the exact processing
gate. The shared source-reading result also exposes that selected processing's
fixed recognition manifest and required gaps, with source/gate validation and
no recognition dispatch. Explicit later reprocessing cannot replace an older
reader target's recognition summary.

The corrected flow also used the document row's actual **PDF 识别、配置与继续**
menu, saved the off OCR/vision settings to this KB, selected **从原件重新识别全部**
and explicitly confirmed one new round. The second task correctly paused again.
Its fixed target and request differ from the first; public application reads at
the old retained target return an identical recognition summary before and after
this continuation. This checks historical storage binding, not native citation
navigation.

The native flow passed against the corrected clean source in 9.08 seconds;
the launcher, including interpreter startup and final process wait, took 11.68
seconds.
The row now says **识别暂停**, **阅读** remains enabled and **提问** stays disabled.
The reader explains that necessary body recognition is unfinished on physical
page 1, indexing and knowledge generation have paused, and the original and
saved results remain available. It still reports knowledge as unpublished.
The original-PDF button was present; launching an external PDF viewer was not
part of this run.

![Paused scan retained in the native document list](issue-165-desktop-x11/07-paused-scan.png)

![Native reader explains the necessary-body gap](issue-165-desktop-x11/08-paused-source-reader.png)

Read-only native audit verified all 22 retained CAS files, the original PDF,
both exact request/processing/manifest bindings and both closed recognition scopes.
Two recognition control-run records exist, with **zero OCR attempts**, zero
recognition results/checkpoints, zero cloud submissions, zero model requests,
zero index revisions and zero model-budget use. The sole knowledge publication
contains only the three KB initialization files; this import published no
knowledge. An inherited startup guard covered the GUI and spawned Python
processes, with four recorded guard loads and no blocked network events; the GUI
also observed no network attempts. All recorded GUI/guard processes had exited
and both task workers were confirmed reaped after the run.

Four public regression tests failed against the unchanged pre-fix source:
document status/actions, retained required gaps, historical summary binding and
the native reader's pause explanation. A later targeted review on `59313c01`
confirmed a separate P1: changing the continuation action while its previous
preview was loading could display the new choice but submit the old action.
An old unknown-resubmission or reprocess action could therefore execute after
the user selected a different operation. Action changes now immediately invalidate
the old preview, obsolete callbacks trigger a fresh read for the latest choice,
and execution checks the action again. A real Qt/LocalIO/TaskManager regression
failed before this fix and passed afterward by requiring the selected
`reprocess_all` to create a new paused target. Both review axes independently
closed this P1 at `526b5074`, with zero new actionable findings. The corrected
source passed clean Ruff, formatting, type checks and 130 focused regressions
(7 optional CPU cases skipped; native 16/16).

Observer failures are retained separately: selecting the base interpreter instead
of the venv, an I/O-drain observation timeout, an overly broad global-file
comparison and an unguarded multiprocessing harness. The first continuation
observer did not commit a highlighted popup selection; its second draft used
the ordinary published-source reader, which correctly returned `None` for the
unpublished paused target. Those two drafts also omitted the inherited guard's
log-location variable, so their startup-hook failures cannot establish guard
coverage. The final run supplies that variable, verifies all guard loads and
reads the explicit retained target from the completed task result. None of these
observer failures establishes a further product defect. This limited UI pass
does not repair the failed CPU text calibration or cover installed CPU import
through the UI, cloud recovery, every setup mode, the full compiler chain,
frozen desktop artifacts, other operating systems or document-scale acceptance.
A10 and G4 therefore remain **insufficient**.

## Actual frozen Debian desktop and TCP HTTP

The [frozen application bundle](issue-165-frozen-debian.json) records two actual
complete PyInstaller builds, rather than the earlier minimal CPU probe.
The first uses committed source `b3d3b63f`; the HTTP correction uses
`c9cff56c`. Each official source export installed the unchanged lock and all
four local SDKs into its own venv. PyInstaller 6.22.2, hooks 2026.7, altgraph
0.17.5 and setuptools 84.0.0 were fixed before freezer execution. Rendering,
Office, CFB and tokenizer inputs were checked against their exact manifests.
Preparation downloaded three unauthenticated, hash-verified static tokenizer
vocabularies (5,285,662 bytes); these were not model or recognition requests.
The second build reused all four vocabulary files without downloading anything.
Both builds and all runtime children ran in fresh Linux network namespaces with
no external interfaces or routes. Only loopback was enabled for TCP HTTP.

All four real entrypoints—`UltraKB`, `UltraKBCLI`, `UltraKBAPI` and
`UltraKBVerify`—were built. The rebuilt entrypoint SHA-256 is
`f54b7f5e8c3f653489726a58b6ac606bcbcb2b74973a7095ac4d321ba70932e7`;
Linux stores the identical four executables as hard links. Each full frozen
inventory maps 18,692 files and 7,765 embedded modules to primary build inputs.
Both complete inventories are archived as lossless gzip companions with the
compressed and original hashes. This is local build evidence; nested dependency,
source and licence redistribution review and clean-OS installation remain outside
this observation. No release was published.

An external observer launched the first actual `UltraKB` executable on private
Xvfb/Qt `xcb`, without importing application code or using editable-source
`PYTHONPATH`. Actual mouse/key input skipped main, OCR and vision independently,
created `FrozenKB`, selected the unchanged 11,973-byte raster PDF, opened its
paused source reader, saved off OCR/vision settings, chose **从原件重新识别全部**,
confirmed that action and exited through the native menu. The reader explains
the necessary body gap on physical page 1. Its original button was present;
an external PDF viewer was not launched.

![Paused scan in the actual frozen desktop](issue-165-frozen-debian/09-paused-scan.png)

![Necessary-body explanation in the actual frozen reader](issue-165-frozen-debian/10-paused-reader.png)

The GUI exited normally with code 0; both task workers, GUI, Xvfb and observer
were reaped. All 22 CAS files and both exact request/processing bindings passed
read-only audit. Both scopes closed with zero OCR attempts/results/checkpoints,
cloud submissions, model requests, index revisions and model-budget use. The
import published no knowledge; only the initial three KB files exist. The old
manifest and binding stayed unchanged after reprocessing. The 310.16-second
observation includes operator input and inspection, so it is not throughput.
GUI peak RSS was not recorded. The 3,016,619-byte persistent KB snapshot is
not a temporary or persistent disk peak.

Actual frozen CLI import and TCP HTTP multipart upload each retained the same
paused page in their own KB. Subsequent observations reused these closed targets
without repeating imports. Both adapters read the old GUI request after its
native reprocessing and returned identical fixed JSON. Real authenticated
`/api/v1/document/source` then exposed a product omission: its response model
dropped the shared reader's `recognition` summary. A public HTTP regression
failed before adding the optional response field and passed afterward; it also
deletes the external original and checks that later reprocessing preserves the
old selected summary without model use.

The corrected complete artifact passed the actual CLI/TCP HTTP read and preview
observation in 10.13 seconds. HTTP retained reading now preserves the exact
`request_id`, `manifest_digest`, classification, gate and required physical-page
`gaps`; an explicitly selected old GUI target keeps its original summary.
Post-read audit checked all 56 CAS files across the three KBs, four closed scopes
and zero inference, model budget or imported knowledge. The API shut down normally.
The native GUI observation remains scoped to `b3d3b63f`; only the API response
model and regression test changed in `c9cff56c`, and its affected seam was rebuilt
and rechecked. This does not establish GUI citation-history navigation.

Failed observations remain archived. An overlong private `TMPDIR` prevented the
first Qt local socket from opening; the same minimal Qt probe failed with and
without a network namespace at 128 bytes and passed at 70 bytes. A short private
temp directory fixed the environment without application changes. That first
observer also lost its GUI exit status during teardown; the successful observer
closes Qt before Xvfb. CLI stdin, response-shape and portable-KB-name mistakes
are retained separately from the actual response-model defect. A later observer
incorrectly requested `required_pages`; the public contract uses `gaps`. Its
corrected run compares the whole fixed summary. None of those observer failures
is promoted to a product or acceptance pass.

The bounded frozen all-off flow adds A10 evidence. That b3/c9 observation did not
exercise installed CPU import through the GUI, online roles or the full compiler
chain; complete resource peaks, other platforms and independent quality/scale
acceptance remain insufficient. The
failed CPU calibration and unadopted critical-code diagnostic remain unchanged.
P9 and the parent issue remain incomplete.

## Actual frozen Debian offline CPU continuation

The [offline CPU desktop evidence](issue-165-frozen-cpu.json) uses candidate
`fda72b77` (`0.1.dev332+gfda72b77b3f3`). Preparing this native flow exposed two
desktop defects: saving a role connection replaced hidden admission limits with
defaults, and the GUI repeated the package installer's completed self-check.
A full settings snapshot also overwrote limits tightened after the dialog loaded.
Role drafts now submit their explicit form fields to the shared locked merge;
saving waits for the initial settings read. Real Qt/LocalIO/public-settings
regressions failed before the corrections and passed afterward, including zero
call budgets and a concurrent time-limit reduction. Package import relies on its
existing integrity check and self-check before atomic installation.

The unchanged lock and previously verified resources produced all four actual
Linux entrypoints without downloading anything. Their shared SHA-256 is
`aa48091050d74861111abfe80fdcf3844c51e1e6eb0db97438bdaaf222bb0bbd`.
The inventory maps 18,692 files and 7,765 embedded modules, including the exact
three changed product modules. Every frozen file and size remained unchanged
after the native observation and CLI reads. The official source archive retains
the 4,369 exported files plus their manifest; it excludes dependency environments
and generated build resources.

An external X11 observer reopened a byte-exact private clone of the earlier
paused GUI KB. It selected **本地 CPU**, used the actual file picker to import
the existing 200,506,878-byte offline package, and observed
**离线包已安装并通过自检。** All 7,330 installed artifacts subsequently matched
their manifest. The captured self-check response reads `UltraKB CPU 42`.
Saving local CPU settings preserved the one-document-call allowance and zero
cloud, download, vision and main-model limits. The original historical KB and
global role defaults stayed unchanged.

![Offline CPU package import and self-check in the frozen desktop](issue-165-frozen-cpu/09-import-self-check-passed.png)

One explicit **补齐未识别范围** confirmation processed the unchanged physical
page. The new fixed recognition result is `ready`, with literal text:
`Pressure is 17 kPa. Never reverse the leads.` The actual original reader shows
that text under physical page 1. The native task receipt records
`awaiting_model_configuration`; no index or imported knowledge was published.
Only the three KB initialization files exist in the sole publication.

![Ready recognition and retained literal physical-page text](issue-165-frozen-cpu/14-ready-recognition-preview.png)

![Recognized body in the actual frozen original reader](issue-165-frozen-cpu/15-recognized-original-reader.png)

Read-only audit verified 30 CAS files, one verified local document attempt, one
result/checkpoint and three closed scopes. Both historical paused manifests,
requests and processing bindings remained byte-identical. Three actual frozen
CLI reads returned the complete retained JSON for those two old targets and the
new ready target. This establishes fixed-target stability; it does not exercise
GUI citation-history navigation or launch an external original viewer.

The process observer saw two owned CPU workers: one installer self-check and
one document attempt. Both raw responses were captured and matched their input
digests and attempt tokens; the installer status, single persisted attempt,
operation journal and task receipt corroborate this bounded flow. Polling alone
is not an exhaustive global call counter or a gate before inference. Native
ledgers contain zero cloud submissions/events, vision quotas, model requests,
model-budget use, index revisions and compilation records. All native children,
GUI, Xvfb and observer exited; the GUI returned 0 without forced cleanup.

The 248.11-second observation includes operator input and inspection. Across
5,001 samples, GUI plus observed descendants reached an aggregate 1,123,212 KiB
RSS and the private UI/TMP directories reached 519,603,864 apparent bytes.
RSS sums shared mappings; neither number is a guaranteed instantaneous or
system-wide peak. The disk scope excludes the existing package, build and global
caches. The post-read persistent KB is 4,499,938 bytes. Separate worker reports
retain initialization/inference time and maximum RSS; these known inputs do not
establish cold/warm, throughput or quality acceptance.

Observer failures remain evidence. Review found a partial-startup cleanup gap;
it was fixed and independently rechecked before execution. The first launcher
then closed stdin immediately because the PTY was omitted. It performed zero UI
operations and zero CPU calls, and all known processes were reaped. A separate
plan and fresh clone kept the PTY open and completed the flow above. Screenshots
17/18 show the task cleanup/details panel despite their observer filenames;
the missing-main-configuration conclusion comes from the native task receipt.

The focused candidate checks passed 30 cases, with seven optional installed-CPU
cases intentionally skipped. Ruff, formatting (1,205 files) and mypy (623
modules) passed in the official export. Initial source review missed a further
P1: a first partial local role override could shadow an inherited global object
and reset its hidden limits. A configuration-only probe reproduced OCR 0→500
and vision 0→16 without inference. The shared writer now seeds that first role
override from the latest global role under the existing locks; real API and Qt
local/inherited/concurrent/revert regressions passed seven cases. The correction
is frozen separately at `8b953756`; its artifact, native configuration check
and completed final full validation are recorded below.
The `fda72b77` full suite was deliberately interrupted after 632.21 seconds for
that new correction; its fixture teardown KeyError and KeyboardInterrupt remain
archived. It is not a completed pass. The earlier bounded native CPU observation
uses explicit local limits and remains within that narrower valid scope.

The [corrected inherited-role evidence](issue-165-frozen-cpu-inherited.json)
records the rebuilt `8b953756` artifact, SHA-256
`1a3ccbfb80e14867dd06d9d1679ad4e4f3ef40efea67a291f2254b66d6db6d70`.
Its complete inventory again maps 18,692 files and 7,765 embedded modules; the
shared settings module matches the corrected source. All files stayed unchanged
after a separate actual frozen GUI observation. A fresh paused-KB clone first
inherited private global OCR/vision limits. After the native dialog loaded,
one deliberate external writer used the public settings API to tighten the
global time limit from 17.5 to 11 seconds. Saving the edited OCR connection in
the actual GUI retained that latest limit, both zero-call caps, hidden
page/byte/pixel/cloud/download limits, attachment allowance and vision output
limit of 1,929 tokens. No continuation, install, import or verification was run.

![Edited connection saved in the corrected frozen desktop](issue-165-frozen-cpu-inherited/07-inherited-role-saved.png)

The controls show the connection edit and save. Hidden values are verified by
the public fixture reads and native configuration, not by visible form fields.
Both old fixed records and 22 CAS files remained exact; only `config.yaml`
changed among the 36 copied KB files. There were no new tasks, imports,
recognition rounds, attempts, model/index/compilation rows or publications.
The GUI exited 0 without forced cleanup, with all recorded processes gone.
This 79.24-second observation includes operator input and the deliberate
concurrent fixture write. Across 1,558 samples, aggregate RSS was 380,296 KiB
and private UI/TMP apparent bytes were 4,229,265; the same sampling limitations
apply. An initial read-only auditor assumed the raw file materialized its
default profile key. Its KeyError and the corrected default projection are
retained, with no source change, GUI rerun or inference.

The corrected export passed 249 focused cases, with seven optional CPU cases
skipped and six live cases deselected (native 15/15). Ruff, formatting and mypy
passed; both independent source reviewers closed the inherited-policy P1 with
zero new actionable findings. The `8b953756` complete offline suite passed:
**3942 passed, 24 skipped, 561 deselected, 386 warnings in 2445.11s (0:40:45)**. Native accounting was 110/149.
All 4,369 exported source files stayed byte-identical;
official source identity, exact file set and all four installed local SDK
origins/provenance were verified again after the suite. Optional installed-CPU
cases stayed disabled. The two actual CPU calls above remain scoped to
`fda72b77`; the corrected native observation intentionally made zero calls.

This adds bounded native offline CPU evidence to A10. The input is a reused
known functional fixture, so the failed eight-page English calibration
(WER 5/27), unadopted critical-code diagnostic and unexecuted independent set
remain unchanged. Online roles, the actual full compiler chain, online scale,
clean-OS installation/release and remaining platform coverage are still missing.
A10, G4, P9 and the parent issue remain **insufficient**.

## Offline CPU whitespace recovery on reused calibration inputs

The [whitespace follow-up](issue-165-cpu-spacing.json) freezes seven source/test
files at `d78e7fb8`. A public prepare/project/read regression first
failed while reusing the old fused result, then passed with a separate generation
and preserved the old fixed result and original PDF. The refined installed-CPU
selection passed **8 cases**, observing nine whole-page workers. The independent
acceptance material was not executed.

The correction inserts spaces only when original CTC character correspondence
and three grayscale ink masks agree on a large physical gap. Missing, malformed
or non-finite evidence preserves the original. It never rewrites non-whitespace
characters or removes existing spaces. Each retained line keeps `model_text`,
original confidence semantics and accepted boundary witnesses. Original crop
ordinals plus final text/bbox checks bind repeated strings to their physical rows.
Both application source digests and the complete policy enter generation/cache
identity. The worker executes verified helper bytes and the parent checks its
actual source/policy receipt; old fixed-result reading stays local.

![Original physical crop with the missing word separators](issue-165-cpu-spacing/original-line-crop.png)

The previous `e6cfe682` eight-page failure remains unchanged. From the clean d78
export, the same eight physical inputs produced exactly the same original model
texts. Four spaces were restored on English page 1; the other seven pages were
unchanged. All eight reused calibration cases now pass the original strict facts
and word-boundary guards: whitespace-normalized CER is zero and English WER is
zero. The old formulas derive CER `.005` and English WER `.02`; these are known
calibration thresholds, not production-default or independent acceptance.
An English-only scoring branch initially divided by zero on Chinese text after
all eight workers completed. Its failure is retained; a provider-disabled fixed
read re-scored those same bytes using the earlier Chinese-WER `null` convention.

Four additional fixed calibration challenges remain **1/4 quality passed**,
including when repeated from the clean export with identical inputs and outputs.
Ordinary codes pass. The decimal/time page still lacks separators around critical
literals, the tracked identifier is already `N W 6 1` in raw model text, and the
duplicated paragraphs already contain `Nw61` instead of `NW61`. The new policy
only adds `Thelimit → The limit` on that decimal page; it does not fix or conceal
the remaining errors. Strict contiguous code/number occurrence checks fail them
even where whitespace-normalized CER or case-folded WER would hide a defect.
Runtime `ready` denotes retained complete OCR evidence, not critical semantic
accuracy. The independent set and all scale expansion stay closed.

All four actual Linux entrypoints were built with the unchanged lock and pinned
resources, with zero downloads or services. Their shared SHA-256 is
`3db3d8900cdf85101cc681b73c1375df0a1f3356974c3f443f59ae8387cb0615`. The inventory maps
20,317 files and 7,766 embedded modules, including the exact standalone
worker/helper sources. The actual frozen CLI initialized a private KB, ran one
explicit generated-pixel self-check and one known-page import. Its native ledger
contains one document attempt/result/checkpoint and one closed scope; 18 CAS
files and the original PDF passed audit. The model's fused line and all four
insertions remain inspectable. Actual frozen CLI and authenticated loopback HTTP
then returned identical complete fixed JSON with zero further CPU work. There
were no cloud, vision, main-model, index or compilation records. Every frozen
file stayed exact after the observations. This does not establish a new GUI,
compiler-chain, installation or other-platform flow.

Failed observer/setup attempts are archived. They include an omitted HOME,
confused OCR mode/backend, an asset-media filter, an HTTP request-method
attribute, two Office prerequisite path layouts and the initial full run stopped
at 197.26 seconds when `du` raced a test-owned deleted directory. These are not
product failures or completed passes. The final namespace owner handles signals
before spawning, cleans PID/starttime/namespace-verified children and counts
transient missing paths during sampling. A detached-descendant SIGTERM diagnostic
passed after preserving its initial InterruptedError/EINTR failure. Disk figures
remain best-effort path samples: concurrent ancestor replacement can redirect
traversal; they are not atomic/global peaks or filesystem/admission isolation.
RSS samples exclude the observer and count shared mappings per child process.

The completed clean-source offline suite passed: **3942 passed, 25 skipped, 561 deselected, 386 warnings in 2769.22s (0:46:09)**.
Ruff, formatting and mypy passed (624 modules); all 4,372 exported files and four
local SDK origins/provenance remained exact after the suite. Eight optional CPU
cases stayed disabled in this full run and were covered by the separate enabled
selection above. The archived observations total 36 local CPU calls; real OCR
cloud, vision and main services stayed at zero. Original 25 dirty files and 32
baseline snapshots remain preserved.

The throwaway logic prototype and its verdict are captured on local branch
`codex/prototype-ocr-spacing-v1` at `da55eabf`; its portable HTML logic was
replayed in Node. Browser visual verification is absent because the `file:`
request was blocked; no alternate serving/browser workaround was used. The
implementation pointer is kept here because GitHub writes were outside scope.
The report separates this bounded recovery from the remaining failed challenges.
P9, independent quality, online scale, the full production compiler chain and the
parent issue remain **insufficient**.

## Offline decimal separators and complete Office sidecar

The [decimal follow-up](issue-165-cpu-decimal.json) retains the earlier d78
whitespace evidence unchanged. The same known decimal page now reads
`The limit is 3.75 V at 07:45.` while preserving the original model output
`Thelimit is3.75 Vat07:45.`. The public prepare/project/read regression first
failed on that symptom, then passed with the original PDF and exact numerical
boundaries intact. The enabled CPU selection passed **9 cases**, observing ten
workers. These are known calibration inputs, not independent acceptance.

![Original decimal-line pixels used by the bounded diagnosis](issue-165-cpu-decimal/decimal-line-crop.png)

The v2 policy adds a relative-gap path after the existing pixel/CTC correspondence
guards. It requires at least two existing strong-CTC space anchors and eight
low-CTC within-word boundaries. Across all three original grayscale masks, the
smallest strong-space gap must exceed the largest within-word gap by at least two
pixels. It inserts spaces only; it preserves non-whitespace characters, existing
whitespace, original `model_text` and confidence semantics. The complete policy
and exact helper bytes remain part of generation/cache identity. On this page,
four separators are retained with witnesses; three use the new relative path.
The 23 old crop observations and seven refusal controls remain unchanged.

All eight reused calibration cases still pass their original truth, strict facts
and word-boundary checks, with zero normalized CER and English WER. The same four
fixed challenges improve from the historical **1/4 to 2/4**: ordinary codes and
the decimal/time page pass; the tracked identifier already contains `N W 6 1`
and the duplicated paragraphs already contain `Nw61` in raw model text. Their
strict literal/case failures remain failures, including where CER or case-folded
WER hides the error. Derived CER `.005` and English WER `.02` apply only to the
original known calibration and remain unfrozen as production defaults.

Those model executions occurred at source `81da6067`. Final source `b553dd48`
changes only packaging, two artifact/size tests and generated build identity:
4,371 other exported files are byte-identical, including the entire OCR path,
parameters and fixtures. The original execution source IDs are retained; the
final package build, native checks and complete offline suite ran separately
from the final 4,375-file export. Its retained source archive was checked member
by member, together with all four local SDK origins and provenance.

The first actual frozen bundle omitted **1,551 Office manifest files** because
generic data collection skipped prepared Python/shared-library payloads. Its
CPU/CLI/HTTP checks passed, but the whole distribution failed completeness. The
spec now explicitly collects the complete prepared Office directory. The final
ordinary directory stays in its intended location throughout build and tests;
all **14,029 manifest files** and manifest bytes match the delivered payload.
The application line limit remains 800 and excludes only generated upstream
Office runtime data, matching the existing lint/type-check scope. A Standards P2
in the first artifact test was closed by using shared inventory/link semantics;
the four legal/wrong-target/escaping probes prove only that checker contract.

All four actual Linux entrypoints share SHA-256
`fd1cda19f8762896fc8b30c42214d728be353f9cfde4c522b48bc5f5ee259505`.
The initial incomplete and final complete bundles have the same executable
bytes; the full **20,317-file / 7,766-module inventory**, Office manifest and
build-info identity distinguish the complete distribution. Executable hash
alone does not prove bundle completeness. The inventory maps primary build
inputs; nested license/source redistribution, clean installation and the
remaining platform matrices are still open.

The final frozen CLI ran one explicit self-check and one known-page import.
Eighteen CAS files and the original PDF match their content hashes; one document
attempt/result/checkpoint and one closed scope are retained. CLI and authenticated
loopback HTTP return identical fixed results, including the original fused model
text, v2 policy and three relative-gap witnesses. There are zero cloud, vision,
main-model, indexing or compilation records. This adds no new GUI, full compiler,
clean-OS or other-platform acceptance.

The complete final clean-source run finished with **2 failed, 3940 passed, 27 skipped, 561 deselected, 386 warnings in 2808.11s (0:46:48)**.
Its only failures were the two concurrent desktop-launch cases: the private
harness TMPDIR made Qt's local-server address 120 bytes and `listen()` reported
`Name error`. A 74-byte alias to the same backing temporary directory passed the
direct production-instance probe. Both the instance implementation and startup
test file are byte-identical to the original approved baseline `1a53e1e`.
With all source bytes unchanged, the entire
desktop-startup file then passed **5 cases in 9.55 seconds**, including both
failed nodes. The original full exit 1 and failure log remain unchanged; this is
a completed full run plus a bounded successful retest, not a clean full pass.
The first retest launcher attempt rejected its new name before spawning; that
preflight failure is retained separately and made zero model/service calls.
The focused selection passed **26 cases**, with ten optional cases skipped;
the separate enabled CPU selection above covers nine CPU cases. Ruff, formatting
and mypy passed (624 modules). All 4,375 exported files, 20,317 actual frozen files
and four local SDK origins/provenance remained exact after full. Native
selected/collected counts are test selection accounting, not a claim that every
selected native node executed. Original 25 dirty files, 32 baseline snapshots
and the main index remain preserved.

This bounded follow-up totals **29 local CPU calls**; earlier committed calls
remain separate. Real cloud OCR, vision and main services and static downloads
remain zero. Sampling is best effort: concurrent ancestor replacement can redirect
path traversal, shared RSS is counted per process, and samples exclude the
observer. The numbers are not global/instantaneous peaks or strict disk admission
bounds. Initial replay/preparation failures, the incomplete Office bundle and
the closed link-contract finding are archived. No browser workaround or new
visual verification was attempted. P9, independent quality, scale expansion,
the full production compiler chain and the parent issue remain **insufficient**.


## Remaining CPU identifiers: bounded diagnosis, no adopted correction

The [identifier diagnosis](issue-165-cpu-identifiers.json) retains the previous
decimal result unchanged. Public retained `read_result`/`project_result` replays
still show no exact `NW61` occurrence on the tracking page or either duplicated
paragraph. These old fixed versions must remain unchanged; a future correction
requires a newly prepared generation at the approved public seam. The retained
read replay is a historical symptom check, not a green regression for new code.

Two new unchanged-parameter local engine measurements reproduced every original
line, physical crop digest, ordinal, polygon and score. CTC directly emits the
extra spaces and lower-case `w`; repeated-row binding has not drifted.

![Original tracked identifier line](issue-165-cpu-identifiers/tracking-line.png)

The frozen material deliberately adds six tracking pixels inside its identifier.
Across the three grayscale masks, code gaps span 8–10 pixels and overlap real
word boundaries at 8–9 pixels. Their retained CTC space probabilities are about
.994–.995, also overlapping genuine word spaces. This evidence does not safely
distinguish which existing spaces should be removed. Strict contiguous code
checks remain failed; their truth and scoring are not relaxed.

![Original duplicated paragraph line](issue-165-cpu-identifiers/duplicate-line.png)

The two duplicate-line `w` choices have probabilities .7614/.7658, with uppercase
`W` alternatives .2382/.2339. Their actual glyph height is 21 pixels in all three
masks, matching same-line `R`/`N`; ordinary x-height glyphs span 15–17 pixels.
These measurements motivate further calibration, but one known page does not
prove a safe general character-rewrite policy. No case rewriting was adopted.

A separately bounded third call changed only `Rec.rec_batch_num` from its pinned
upstream default 6 to 1. The two short-line normalized widths changed from 1180
to 771/774, with original crops and models exact. Both `Nw61` outputs remained.
Batch size alone did not fix this known page; production parameters remain
unchanged. Other preprocessing explanations remain untested.

The three standalone diagnostic calls are separate from the previous committed
29-call follow-up. Their owned offline namespaces ended without remaining
processes; product-worker starts, new public recognition requests, cloud OCR,
vision, main-model services and independent/scale calls were zero. No model or
dependency changed. Resource figures retain the earlier best-effort sampling
limits. The full suite was not repeated for this diagnosis/documentation-only
change; the previous full failure and successful whole-file environment retest
remain exactly as recorded. Known quality stays **2/4**. P9, parent, independent
quality, scale, remaining desktop/platform and real-service acceptance remain
**insufficient**.


## Final frozen native desktop: local CPU Save and decimal continuation

[issue-165-cpu-decimal-native.json](issue-165-cpu-decimal-native.json) records one native X11 observation of the same
`b553dd480fe6267c02c0110d2923743194d84eb1` frozen Linux bundle. Complete inventory
verification still matched **20,317 files** before and after the run; the reused
installed profile matched **7,330 artifact digests**. No production source,
test, model, profile or parameter changed, and no installation/import/self-check
was performed in this follow-up.

The private known decimal fixture was first imported with OCR off. Native Save
then selected local CPU while preserving the fixed one-call/page admission,
zero cloud/download/vision limits and zero main-model budget. Exactly one native
Confirm Continue produced one captured and persisted verified CPU attempt. The
refreshed native preview showed `ready` and the expected literal decimal/time
text; the native original text reader displayed the same retained body.

![Final frozen ready preview](issue-165-cpu-decimal-native/ready-preview.png)

![Final frozen native original text reader](issue-165-cpu-decimal-native/original-reader.png)

The old **17 CAS files** and fixed native records stayed exact; all **25 current
CAS files** passed digest verification. Two actual frozen CLI old/new reads
preserved the old response and returned the new fixed manifest. The native task
receipt is `blocked` with `awaiting_model_configuration`, and model/index/compiler
request tables stayed empty. Task detail screenshots show a completed cleanup
stage; their observer filenames do not establish the missing-model reason.
No external PDF launch or GUI citation-history navigation was exercised.

The GUI exited naturally with code 0 and every recorded owned process was
reaped. The 313.39-second observation includes operator input and inspection;
it is not throughput evidence. External process sampling saw one CPU worker,
corroborated by the one-call quota, raw response and native verified attempt.
This **one new product CPU call** is separate from the earlier 29 local calls
and the three identifier-diagnostic calls. Real cloud OCR, vision and main-model
calls remain **0**.

The preparation audit's nonexistent task-table name and a local metadata helper
`NameError` are retained. Completion corrected only the read-only audit; it did
not repeat init/settings/add or launch a GUI/model retry. All 16 screenshots and
the native evidence are archived in the companion raw asset.

Historical full-suite failures and the startup retest remain unchanged; no new
full suite was run for this evidence-only follow-up. Known challenge quality is
still **2/4**. Independent quality, scale, new installation/clean-OS and real
services remain unexecuted, so **P9 and parent #165 remain insufficient**.

## Shared read-only recognition diagnostics across entrypoints

[issue-165-recognition-diagnostics.json](issue-165-recognition-diagnostics.json) records P7 step10 at source `d9e402c86e4f7673fb2ebefd318f78282d9b9a18`. CLI `recognition read REQUEST_ID --diagnostics`, authenticated HTTP `diagnostics=true`, and the native “诊断与恢复” tab share one read case. They report operation/run/attempt identities, model/OCR budgets, fixed processing/target, durable cutpoint and explicit next-step hints. Detailed runs and attempts each stop at 20 records; complete counts and older unknown submissions remain visible.

Authorization and all facts use one explicit read-only WAL snapshot. Active recovery details return busy while ordinary historical frozen text stays readable. Desktop preview uses a pure snapshot without reconciling abandoned rounds. Unknown submissions require explicit resubmission or route switching; known-job continuations keep their persisted state. Verified captures with missing necessary images still offer asset collection. Suggestions require a fresh preview and explicit action.

Seventeen observed diagnostic RED/GREEN slices covered 12 public-boundary cases; bounded-history characterization and the review-driven read-transaction correction are identified separately. The full run exposed six history-image failures under an aliased TMPDIR. One minimized public case failed on both the preceding b553 and d283 sources and passed when only TMPDIR became canonical. A permanent alias parameter failed before the product change and passed after canonicalizing the shared private temporary-directory parent. Ownership, relative-path, symlink, integrity and cleanup checks remain intact.

The final immutable-source focused selection passed **105 passed, 1 warning in 140.20s (0:02:20)** (native 12/12). Ruff, formatting and mypy over 625 files passed. Both review axes reported zero remaining source findings. The final complete offline run finished **3955 passed, 27 skipped, 561 deselected, 386 warnings in 2502.30s (0:41:42)**, status **passed**. All 4,377 exported source files stayed exact.

The preceding d283 complete run remains failed: **7 failed, 3947 passed, 27 skipped, 561 deselected, 386 warnings in 2953.72s (0:49:13)**. Six failures have the confirmed alias trigger above. The separate import-progress assertion expected `existing.md` while its asynchronous label said “正在核对…”. Four original isolated passes established no cause. A later passive probe showed that the old assertion could also pass before the GUI observed withdrawal, then displayed “已撤下” with the same historical body. The corrected test waits for that visible state as well as availability, retaining its filename/body assertions and 45-second bound. This is a test synchronization correction, not a new claimed behavioral RED or product change. An invalid first diagnostic launcher is marked as setup failure. The intermediate b017 complete-suite attempt was explicitly interrupted by SIGTERM after 2,544 progress markers and one failed node; it is not a completed suite. Its log, result, source postcheck and cleanup remain archived alongside the two complete runs.

The final Linux bundle maps 20,317 files and 7,767 embedded Python modules, including 14,029 Office files. Four actual frozen CLI reads and five loopback HTTP GETs agreed over the two retained b553 requests; authentication rejected the unauthenticated GET. API cleanup used controlled SIGTERM (exit −15), with no remaining namespace children, rather than a claimed natural exit.

External X11 input opened the final executable's diagnostic tab and refreshed it once. Visible request, target, run, attempt and budgets matched public JSON. The GUI exited naturally with code 0 in 77.41 seconds; no forced descendant cleanup or leftover processes occurred. All 24 recognition/execution/target tables, 25 CAS files, the original 39-file fixture and historical plain-read digest stayed exact. New OCR/model/service calls, installs, imports, self-checks and downloads were all zero.

![Final frozen native diagnosis over retained facts](issue-165-recognition-diagnostics/native-diagnostics.png)

Known quality remains 8/8 calibration and 2/4 fixed challenges. Independent quality, scale, real services, the full production compiler chain and other platforms remain insufficient; **P9 and parent #165 remain incomplete**.

## Frozen setup: enabled global roles remain skipped

[issue-165-frozen-setup-global.json](issue-165-frozen-setup-global.json) records one additional native X11 run of the same final `d9e402c8` Linux bundle. Its 20,317 files and 7,767 embedded modules remained exact before and after. The current committed product at `844ec003` differs from that source only in evidence. No production source, test, model, dependency or parameter changed.

The isolated fixture had globally enabled cloud OCR and dedicated vision with explicitly synthetic `.invalid` endpoints and keys. Vision remained unverified; the main model had no key. The actual wizard still offered independent optional pages, defaulting to off. External input inspected local/cloud OCR and dedicated/reused vision without installing, importing or testing. Returning from vision retained the cloud draft. Explicitly skipping both roles, then returning through their pages, visibly kept both off. The first confirmation review created nothing; returning to change the name and confirming once created only `SkipInheritedKB`.

Two actual frozen CLI settings reads confirmed global OCR/vision still enabled and the new KB explicitly off. The global role configuration and synthetic credential file stayed exact; only the expected one-KB registry entries changed. No local credential file was created. All 96 native tables stayed exact across those reads, with recognition, execution, model-budget, source and processing tables empty. The one initial template publication and six verified CAS files are normal empty-KB initialization, not model or compilation output.

![Native back-navigation keeps OCR skipped](issue-165-frozen-setup-global/back-ocr-off.png)

The GUI exited normally through its menu with code 0 after 208.49 seconds, including operator inspection. The process observer saw no CPU workers, cleanup or remaining children; no profile directory or temporary files remained. Sampled aggregate GUI/descendant RSS peaked at 374,368 KiB and sampled private UI/temporary apparent bytes at 3,811,829; these retain the observer's sampling limits and are not throughput measurements. The private network namespace had no external routes, and all connections were synthetic. This proves no real-service traffic, without claiming a packet capture of every attempted network syscall. Ctrl+Q had no visible effect; normal exit used the actual menu.

All 15 screenshots, plans, observer sources, settings reads, native SQLite/CAS snapshot and resource records are retained in the raw archive. This evidence-only follow-up does not repeat or replace the preceding **3955 passed, 27 skipped, 561 deselected** full suite. Partial-save failure, real services, independent quality, scale, production compiler and other platforms remain unverified. Known challenge quality stays **2/4**; **P9 and #165 remain incomplete**.

## Partial optional settings save: retained warning

[issue-165-partial-setup-save.json](issue-165-partial-setup-save.json) records a real frozen-desktop failure and its correction at source `3c537a743cb67a0ddffbdf188e31576c975b447c`. A one-shot external libc filesystem fixture returned EIO only for the first replacement of the final new KB configuration, after private initialization. Rollback preserved the readable KB and initial OCR/vision off overrides. The original `d9` desktop nevertheless lost its status-only “识别设置未保存” message when asynchronous opening updated the status bar. That failed native observation remains separate.

The correction keeps the partial-save message in an asynchronous plain-text notification owned by the main window. It survives closing the wizard and ordinary status changes; successful saving retains its previous behavior. The public Qt boundary test used the real creation/settings path and external filesystem error: **1 failed, 1 passed** before the fix, then the identical test files produced **2 passed**. Both source review axes reported zero actionable findings.

The final 4,380-file source export passed Ruff, formatting and mypy over 625 source files. Its relevant selection passed **56 tests, native 12/12**. Its complete offline suite finished **3957 passed, 27 skipped, 561 deselected, 386 warnings in 2673.37s (0:44:33)**; all exported source bytes stayed exact, and its owned namespace ended without forced cleanup, remaining children or CPU-worker starts. The preceding d9 complete pass and all older failures/interrupted runs remain unchanged.

The new four-entry Linux bundle maps 20,317 files and 7,767 embedded modules. Repeating the exact EIO scope in one native X11 launch showed the message after KB opening; two captures 33.37 seconds apart retained identical notice pixels. A single OK dismissed it without another config write or inference. Two actual frozen CLI settings reads confirmed safe off overrides and unchanged global roles/fixture credentials; all 96 native tables remained exact across those reads. The empty KB's one template publication and six verified CAS files are initialization, not model output.

![Partial settings warning remains after the new KB opens](issue-165-partial-setup-save/after-fix.png)

The corrected GUI exited normally with code 0 in 192.68 seconds, including operator inspection. Its original post-auditor failed an incorrect whole-black screenshot assertion. Reopening original screenshot07 individually and checking RGB pixels confirmed the normal main window; black pixels are only outside its 1320×900 area. The failed auditor is retained, and read-only postprocessing corrected the interpretation with no new GUI or CLI executions. This was an observer interpretation error, not an established product rendering failure.

The raw archive retains both native observations, all screenshots, actual EIO/rollback records, same-test RED/GREEN, source checks, complete-suite results and the audit correction. New real CPU/cloud OCR/vision/main-model calls, profile installs, downloads, independent quality and scale calls were zero. Known challenge quality stays **2/4**. **P9 and parent #165 remain incomplete.**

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
- Latest clean source full suite at `f534edc`: 3,927 passed, 26 skipped,
  561 live tests deselected in 2,341.27 seconds (39:01), with no failures.
  The optional installed-CPU cases were not enabled in this full run. Its
  native accounting was 104/143 as reported by the test harness.
- Final affine correction at `828504a`: 87 passed in 178.57 seconds from the
  separate clean export, including every recognition test, application boundaries,
  module sizes and all seven installed-CPU cases (native 7/7 for this selection).
  Only `blank_page.py` and its public gate regressions changed after the full-suite
  snapshot. The final working-tree CPU/gate selection also passed all 26 cases.
- Final desktop source full suite at `526b5074`: 3934 passed, 26 skipped, 561 deselected, 386 warnings in 2400.88s (0:40:00). All 4,496 tracked files stayed byte-identical; UltraKB and the four local SDK origins were verified inside that export. Native accounting: 106/145.
- Frozen HTTP correction at `c9cff56c`: **3,937 passed, 24 skipped, 561 live
  tests deselected**, 386 warnings in 2,347.21 seconds (39:07), with no failures.
  The official export's 4,369 source files stayed byte-identical. After the suite,
  official source verification rechecked the exact application file set and all
  four local SDK versions, paths and provenance. The source manifest also matched
  all pre-suite static checks. Native accounting was 106/145; selected layers
  were 922 unit and 3,039 integration cases. This clean export passed Ruff,
  formatting (1,205 files) and mypy (623 modules).
- The same candidate's focused selection initially had 178 passes and one
  file-size failure: copying ignored Office prerequisites into the package made
  the detector scan third-party Python standard-library files. The failed log is
  retained. Moving only that runtime outside the source and adding the normal
  resource symlink preserved all 14,029 file hashes and all exported source bytes;
  the single failed gate then passed without changing tests or thresholds.
  The full-suite result above uses this normalized resource layout.
- Desktop pause/action correction at `526b5074`: 130 passed, 7 optional CPU cases
  skipped in 207.79 seconds; native 16/16. The source and all four local SDK imports
  were checked inside the frozen export. An earlier interrupted broad run at
  `59313c01` omitted SDK path isolation and is not acceptance evidence; its three
  observed failing cases passed in the corrected five-case environment retest.
  The run stopped when the separately reviewed action P1 required a new freeze;
  pytest also reported an interrupted-fixture teardown error.
- `ruff check .`: passed. `ruff format --check .`: passed (1,209 files at the final run).
  `mypy ultrakb`: passed (623 modules at the final run).
  The separate clean export also passed Ruff, formatting (1,205 files, excluding
  four unrelated untracked test/helper files) and mypy (623 modules).
- Independent spec and repository-standards reviews completed against the fixed
  opening HEAD; all actionable findings were fixed and rechecked. No unresolved
  actionable finding remained in the final reviewed implementation at `da848b0`.
  The implementation commit changed only evidence after that review. The later
  corpus/blank-page follow-up was reviewed separately at `828504a`; both axes
  rechecked and closed their shear finding with zero remaining actionable findings.
  The desktop follow-up was rechecked at `526b5074`; both axes closed the action
  P1 and reported zero new actionable findings. The clean export passed formatting
  for 1,206 files and type checking for 623 modules.
  The frozen HTTP source/evidence follow-up at `c9cff56c` was finally reviewed
  against the same approved opening HEAD after the complete suite finished.
  Both axes verified the final results and reported zero actionable findings.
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



<!-- ISSUE165_TYPED_CONSUMERS -->
## Typed PDF consumers and historical work compatibility — 2026-10-27

The [typed-consumer companion](issue-165-typed-consumers.json) binds the final source to
`631944d0637010d16172a7e6e3f17b2ff0f58241` and the official source archive to
SHA-256 `942dd9e4c73ede72ef2de3e8073c9a301d79f8deb879bf306a68a509de63fddf`. All 4,387 selected source files
remained byte-identical. The original25 dirty files and32 baseline snapshots
were preserved; unrelated navigation work stays outside this snapshot.

Short compilation and Markdown query aliases now retain native/OCR/visual kinds,
image uncertainty and exact physical-page provenance. Structured author references
exclude generated Reader labels, separators and visual observations, including
observations that repeat an author's words. Legacy request3 bytes remain fixed;
new work records request4. Delivery checks independently verify the actual original
character domain. Complete page coverage is required before using normalized
coordinates. Historical v1/v2 diagnostic metadata keeps accepted-response protection;
unknown versions block maintenance without rewriting accepted records.

Final static checks passed. The focused selection reported **355 passed, 15 deselected, 90 warnings in 220.72s (0:03:40)**.
The single final complete run reported **3978 passed, 27 skipped, 561 deselected, 402 warnings in 2865.64s (0:47:45)**.
Two source review axes reported zero actionable findings before these checks.
The four-entry Linux package and its20,317-file inventory were built from this
source; all changed runtime module input hashes match, including the new request
contract module. This follow-up makes no fresh native-UI/platform acceptance claim.

The actual final11-page native-text import/index/structured-summary/Reader/question
chain used20 scripted loopback requests. An intentional generated-label reference
was rejected before a corrected author-copy response published. A separate
immutable3c→631944 public continuation retained its original work, budget, accepted
summary and request record, sending only the missing plan: two total requests,
one before cancellation and one after continuation. These final probes used no
actual CPU OCR, vision or real model service. The early known-calibration short
chain used one installed CPU worker; it retains its older3c source identity.

Original failed observations and corrections remain in compressed raw evidence:
the early zero-send recompile assumption was wrong, two tuple/list comparisons
were harness errors, and the first resume receipt query used an invalid column.
The genuine old-work request mismatch and each valid test RED remain separate
from those harness errors. The final compatibility RED had3 failures/26 passes;
the same test bytes then passed all29 cases. Intermediate v1–v3 focused runs
were separate and had no new full run. The v4 complete suite recorded one stale
new-work version assertion failure with3,977passes; that test was corrected to
check the current version and its retention before the final v5 full run. No failed receipt was replaced by a pass.

The fixed challenge quality remains **2/4**; CPU profiles/models and independent
outputs were not retuned. Usage values are synthetic. Real services remain deferred;
independent quality, gradual actual scale and remaining native/platform acceptance
are insufficient. **P9 and the parent issue remain incomplete.**
<!-- /ISSUE165_TYPED_CONSUMERS -->







<!-- ISSUE165_LOCAL_HELDOUT -->
## Held-out local CPU pilot — 2026-10-27

The [new local pilot](issue-165-cpu-independent.md) ran8 actual CPU calls on8 separately
frozen one-page inputs at source`631944d0637010d16172a7e6e3f17b2ff0f58241`. Positive quality
passed4/5; safe table/formula/unreadable negative behavior passed3/3. The declared
pilot **failed**: both `VW93` codes became `Vw93` in raw model output. Existing
calibration thresholds and critical checks were preserved. Inputs, source and all
7,330 CPU artifacts stayed exact; no retries, tuning, real services or larger-page
stage followed. This adds bounded held-out local evidence, not broad independent,
native/platform or P9 acceptance. Previous known challenges remain2/4.
<!-- /ISSUE165_LOCAL_HELDOUT -->

## Open gates and controlled next acceptance

G1 has positive Debian amd64 installed-engine evidence. G2 has actual locked-SDK
loopback image transmission, but target OCR/vision probes were explicitly deferred.
G3 has offline fixed-input consumer evidence; the actual short/long production
model chain remains insufficient. **G4 is not passed.**

The deferred G2 probe is a proposal, not authorization: two single-page OCR jobs
from the fixed readable synthetic scan and two image-only observations of the
distinct wordless diagrams, concurrency one, at most 300 seconds overall, no
automatic POST retry, and at most 16 total cloud requests including polling and
downloads. Before execution, freeze the exact transmitted image hashes, endpoint
deployment/model identity, profile/prompt, captured paired settings and a finite
fee ceiling. A fee ceiling and permission to transmit are currently absent, so
the permitted target-service call count remains zero. Expected evidence is the
actual job/protocol lifecycle, transmitted pixels, critical text or diagram facts,
raw non-secret output, usage/cost or an explicit unknown, elapsed time and durable
source-bound receipts. This small probe would not replace independent P9 quality
or scale acceptance.

| Acceptance group | Current conclusion |
| --- | --- |
| A1 classification; A5 pause/original; A6 cache/history | Offline behavior passed; independent real-service acceptance insufficient |
| A2 body/structure; A3 isolated observations; A4 page/assets | Protocol/evidence behavior passed; actual target output quality insufficient |
| A7 jobs recovery; A8 paired settings; A9 budget/stop/batch | Offline behavior passed; production deployment acceptance insufficient |
| A10 three-entry / native desktop | Shared entrypoints and offscreen Qt passed; Debian source/frozen X11 all-off flows, frozen CLI/TCP HTTP fixed reads, and bounded frozen offline CPU import/single-page continuation passed; remaining flows, release and platform matrix insufficient |
| A11 scale and full chain | Insufficient: no actual online 8→32→128→500-page run; the reused eight-page calibration passes, but the same four fixed challenges pass only 2/4 after decimal separator recovery, and broader independent/scale acceptance remains insufficient; the separate bounded held-out local pilot is reported above |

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

<!-- ISSUE165_CPU_CASE -->
### CPU字形大小写恢复及最终离线验证

[e4d44aecb872固定源码记录](issue-165-cpu-case.md)：3978 passed, 30 skipped, 561 deselected, 402 warnings in 2569.55s (0:42:49)；实际CPU回归12测试/13推理通过，Linux四入口及冻结CLI自检通过。

新独立集正文3/5、安全负例3/3，质量失败。已知挑战从2/4改善为3/4；旧独立集已转校准，8/8不能当作新验收。首次通用评分16/23和按原协议重评21/23均保留。`Sw_730`、`Wood`和带字距字码仍未解决，真实服务、规模及其余平台证据仍不足，P9与父任务保持未完成。
<!-- /ISSUE165_CPU_CASE -->
