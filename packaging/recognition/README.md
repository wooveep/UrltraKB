# Optional CPU profile

The authoritative universal hash lock is
`ultrakb/recognition/assets/cpu-requirements.lock`; `requirements.in` records its two direct dependencies.
Regenerate explicitly with `uv pip compile --generate-hashes --universal packaging/recognition/requirements.in -o ultrakb/recognition/assets/cpu-requirements.lock` and review every dependency change.

CPU inference is never imported into the main application. The explicit installer copies a private standalone
CPython 3.12.13 distribution, installs the hash-locked wheels, copies the wheel's pinned PP-OCRv4 assets and
bundled OFL font, inventories their digests, and runs an isolated generated-image self-check before publication.
No implicit installation or cloud fallback is allowed. The engine uses one CPU thread and an OS-owned device lock.

RapidOCR/model assets are Apache-2.0, ONNX Runtime is MIT, the Source Han Sans font is SIL OFL 1.1, and the
private Python and transitive packages retain their bundled license metadata. Import/export includes those
licenses. Source and frozen app code share the installer and worker; the frozen app includes `cpu_worker.py`
as source because the independent interpreter executes it directly. See `docs/pdf-recognition.md` for usage
and the explicitly incomplete platform/quality/scale evidence.
