# Held-out local CPU pilot — 2026-10-27

**The declared local pilot failed quality.** Measurement completed normally:
positive cases **4/5**, safe negative behavior **3/3**. These groups are separate;
retaining structure/unreadable gaps does not compensate for a missing positive fact.
[Machine report](issue-165-cpu-independent.json) · [exact raw evidence](issue-165-cpu-independent/raw-evidence.json.gz).

Source: `631944d0637010d16172a7e6e3f17b2ff0f58241`. Eight separate one-page synthetic PDFs,
truth, rendered inputs, the installed Profile, code and existing calibration
thresholds were fixed before the first model call. Ordinary CER ≤0.005 and English
WER ≤0.02 came from the previously retained eight-page calibration; the same
scoring function bytes were reused. No profile/model/parameter/source change,
new install, real service, retries or larger-page stage was performed.

| Case | Verdict | CER / English WER | Actual gate |
| --- | --- | --- | --- |
| bakery | passed | 0.000000 / 0.0 | ready |
| seedlings | passed | 0.000000 / n/a | ready |
| ticket-panel | passed | 0.000000 / 0.0 | ready |
| parcel-tracking | passed | 0.000000 / 0.0 | ready |
| survey-copies | failed | 0.010526 / 0.0 | ready |
| mixture-table | passed | n/a | paused_required_body_gap |
| spring-formula | passed | n/a | paused_required_body_gap |
| unreadable-label | passed | n/a | paused_required_body_gap |

In `survey-copies`, both literal `VW93` occurrences became `Vw93` in the
**raw model text** as well as retained readable text. CER was0.010526;
case-folded English WER was0. The exact case-sensitive code check failed.
The original input, output and failed verdict remain intact; no answer-guided
rewrite, parameter adjustment or inference rerun followed this result.

The table/formula cases retained text candidates and actual page evidence while
keeping explicit required structure gaps. The deliberately unreadable scan had
an actual completed CPU receipt and remained unverified. A timeout, quota issue,
failed worker or absent receipt cannot satisfy these negative checks.

The isolated run made **8 actual CPU calls** with8 distinct worker PIDs,
concurrency1 and0 target-service calls/downloads. Execution took
13.264s; the namespace observer took
14.317s. Sampled aggregate RSS reached
497,932KiB and private apparent disk reached
20,401,593bytes. Sampling is not an atomic
peak; shared mappings count per process. No forced cleanup or live descendants
remained. Per-worker initialization/inference is retained; no hot resident-engine
or cold-OS-cache performance claim is made.

All8 archived original PDF→frozen source/revision→actual admitted grayscale PNG→
raw CPU response byte chains were checked. All4,387 exported source files and
7,330 installed CPU artifacts remained exact. Original25 dirty files,32 baseline
snapshots and old CPU reports stayed intact. No unchanged full suite/build was
repeated; the earlier3978-pass regression remains engineering evidence for631944.

Review corrected four distinct pre-execution measurement issues: missing receipts
could falsely pass negatives, profile needed actual post-checks, the common
deadline needed an absolute cancellation guard, and input/frozen byte provenance
needed a retained chain. The v1 pilot/runner was never used to run the product or
CPU. The archived v1 scorer was loaded only in zero-inference measurement
selfchecks, which reproduced three false passes and confirmed the v2 blocks.
The original pre-execution receipt remains intact; its v1-execution flag refers
only to the product/CPU pilot, as explicitly scoped in the machine report.
An initial wrong interpreter alias prevented the generator from starting; that
exit127 is also retained and is not a product or OCR failure.

The new domains/text/pixels were frozen before recognition and did not tune this
source. This is a bounded synthetic held-out pilot, **not blind human or broad
independent acceptance**. Its outputs are now known; using them for future tuning
makes them calibration/regression data and requires a fresh later acceptance set.

Known calibration challenges remain2/4. This new positive set is4/5. Both retain
critical-code failures. Real OCR/vision/main-model probes remain deferred;
independent broader quality, gradual actual scale and remaining native/platform
acceptance are insufficient. **P9 and the parent issue remain incomplete.**
