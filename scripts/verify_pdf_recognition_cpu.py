"""Explicit offline CPU smoke evidence using retained generated calibration/acceptance pages."""

import argparse
import hashlib
import json
import os
import platform
import sys
import time
from pathlib import Path


def _deny_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise PermissionError("CPU verification is offline; network access is disabled")


def _layout_report(args, adapter):
    from recognition_fixtures import write_corpus
    from recognition_layout_fixtures import LAYOUT_TRUTH

    from ultrakb.recognition import RecognitionSettings, prepare_pdf, project_result, read_result
    from ultrakb.recognition.store import RecognitionStore
    from ultrakb.storage.catalog_store import CatalogStore
    from ultrakb.storage.database import create_database

    corpus_dir = args.output / "corpus"
    corpus = write_corpus(corpus_dir)
    manifest_digest = hashlib.sha256((corpus_dir / "manifest.json").read_bytes()).hexdigest()
    started, records = time.monotonic(), []
    for sample in corpus["samples"]:
        kind, split = sample["kind"], sample["split"]
        if kind not in LAYOUT_TRUTH[split]:
            continue
        remaining = 300.0 - (time.monotonic() - started)
        if remaining <= 0:
            raise TimeoutError("The fixed 300-second offline verification limit expired")
        root = args.output / (split + "-" + kind)
        identity = create_database(root)
        original = corpus_dir / sample["file"]
        revision = CatalogStore(root, identity).admit(original, source_key=sample["file"])
        settings = RecognitionSettings(
            ocr="auto",
            max_pages=1,
            max_ocr_calls=1,
            max_vision_calls=0,
            max_seconds=min(60.0, remaining),
        )
        before = time.monotonic()
        result = prepare_pdf(
            root,
            identity,
            revision.revision_id,
            operation_id=sample["file"],
            settings=settings,
            ocr=adapter,
        )
        frozen = read_result(root, identity, result.request_id)
        text, observations = project_result(frozen).text, []
        store = RecognitionStore(root, identity)
        for asset in frozen.assets:
            if asset.media_type != "application/octet-stream":
                continue
            value = json.loads(store.read_asset(result.request_id, asset.digest))
            if value.get("engine") == "rapidocr":
                observations.append({"capture_sha256": asset.digest, **value})
        truth = sample["truth"]
        facts = [truth["heading"], *truth["lines"], "Read only"] if kind == "screenshot" else []
        fact_checks = [
            {"fact": fact, "present": "".join(fact.split()) in "".join(text.split())}
            for fact in facts
        ]
        structure = kind in {"table", "formula", "columns"}
        expected_gate = "ready" if kind == "screenshot" else "paused_required_body_gap"
        coverage_verified = bool(observations) and all(
            observed["completed_input_digest"] == frozen.pages[0].image.digest
            for observed in observations
        )
        behavior_passed = (
            frozen.gate == expected_gate
            and coverage_verified
            and all(check["present"] for check in fact_checks)
            and (
                not structure
                or bool(text.strip())
                and any(gap.required and "structure" in gap.reason for gap in frozen.gaps)
            )
            and (
                kind != "unreadable"
                or any(gap.required and gap.status == "unverified" for gap in frozen.gaps)
            )
        )
        records.append(
            {
                "split": split,
                "kind": kind,
                "sample_sha256": sample["sha256"],
                "elapsed_seconds": time.monotonic() - before,
                "manifest_digest": result.manifest_digest,
                "gate": frozen.gate,
                "expected_gate": expected_gate,
                "behavior_passed": behavior_passed,
                "facts": fact_checks,
                "text": text,
                "gaps": [gap.model_dump(mode="json") for gap in frozen.gaps],
                "input_digest": frozen.pages[0].image.digest,
                "observations": observations,
                "frozen_limits": settings.model_dump(mode="json"),
                "quality_scope": "clear synthetic UI facts"
                if kind == "screenshot"
                else "safe structure/unreadable negative; not full structure quality acceptance",
            }
        )
    assert (
        manifest_digest == hashlib.sha256((corpus_dir / "manifest.json").read_bytes()).hexdigest()
    )
    return {
        "mode": "offline-installed-cpu-layouts",
        "platform": platform.platform(),
        "machine": platform.machine(),
        "profile_id": adapter.manifest["profile_id"],
        "profile_sha256": hashlib.sha256((args.profile / "profile.json").read_bytes()).hexdigest(),
        "corpus_manifest_sha256": manifest_digest,
        "frozen_execution_scope": {
            "documents": 10,
            "pages_per_document": 1,
            "max_ocr_calls": 10,
            "max_vision_calls": 0,
            "max_seconds": 300,
            "cloud_cost": 0,
        },
        "network_policy": "parent socket audit guard and isolated CPU worker audit guard",
        "real_cloud_ocr_calls": 0,
        "real_vision_calls": 0,
        "records": records,
        "behavior_passed": len(records) == 10 and all(row["behavior_passed"] for row in records),
        "quality_acceptance": (
            "insufficient: synthetic examples, no calibrated independent thresholds"
        ),
        "scale_acceptance": "insufficient: one physical page per layout document",
        "elapsed_seconds": time.monotonic() - started,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--layouts",
        action="store_true",
        help="Freeze the full synthetic corpus and verify ten one-page CPU layout cases",
    )
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    args.output.mkdir(parents=True)
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    sys.addaudithook(_deny_network)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    from recognition_fixtures import ANSWERS, make_pdf

    from ultrakb.recognition import RecognitionSettings, prepare_pdf, read_result
    from ultrakb.recognition.local import LocalOCR
    from ultrakb.storage.blobs import read_bytes
    from ultrakb.storage.catalog_store import CatalogStore
    from ultrakb.storage.coordination import storage_stage
    from ultrakb.storage.database import create_database

    adapter = LocalOCR(args.profile)
    if args.layouts:
        report = _layout_report(args, adapter)
        path = args.output / "report.json"
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        print(json.dumps({"report": str(path), "behavior_passed": report["behavior_passed"]}))
        if not report["behavior_passed"]:
            raise SystemExit(1)
        return
    records = []
    for split in ("calibration", "acceptance"):
        root = args.output / split
        identity = create_database(root)
        original = make_pdf(args.output / (split + ".pdf"), split=split)
        revision = CatalogStore(root, identity).admit(original, source_key=split)
        settings = RecognitionSettings(ocr="auto", max_pages=2, max_ocr_calls=2, max_seconds=60.0)
        start = time.monotonic()
        result = prepare_pdf(
            root, identity, revision.revision_id, operation_id=split, settings=settings, ocr=adapter
        )
        frozen = read_result(root, identity, result.request_id)
        pages = []
        for number, truth in enumerate(ANSWERS[split], 1):
            evidence = next((e for e in frozen.evidence if e.page == number), None)
            observation = {}
            if evidence:
                with storage_stage(root, identity, read_only=True) as db:
                    candidate = json.loads(read_bytes(db, evidence.result_digest))
                    observation = json.loads(read_bytes(db, candidate["raw"]["digest"]))
            pages.append(
                {
                    "page": number,
                    "truth": truth,
                    "recognized": evidence.text if evidence else None,
                    "exact_truth_present": bool(evidence and truth in evidence.text),
                    "normalized_truth_equal": bool(
                        evidence and "".join(truth.split()) == "".join(evidence.text.split())
                    ),
                    "input_digest": frozen.pages[number - 1].image.digest,
                    **{
                        key: observation.get(key)
                        for key in (
                            "initialization_seconds",
                            "inference_seconds",
                            "max_rss",
                            "max_rss_unit",
                        )
                    },
                }
            )
        records.append(
            {
                "split": split,
                "source_sha256": hashlib.sha256(original.read_bytes()).hexdigest(),
                "elapsed_seconds": time.monotonic() - start,
                "gate": frozen.gate,
                "manifest_digest": result.manifest_digest,
                "pages": pages,
                "frozen_limits": settings.model_dump(mode="json"),
            }
        )
    report = {
        "mode": "offline-installed-cpu-smoke",
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python_version": adapter.manifest.get("python_version"),
        "profile_id": adapter.manifest["profile_id"],
        "profile_sha256": hashlib.sha256((args.profile / "profile.json").read_bytes()).hexdigest(),
        "real_cloud_ocr_calls": 0,
        "real_vision_calls": 0,
        "records": records,
        "quality_acceptance": "insufficient: independent quality gates not calibrated",
        "scale_acceptance": "insufficient: two physical pages per document only",
    }
    (args.output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(
        json.dumps(
            {
                "report": str(args.output / "report.json"),
                "pages": sum(len(r["pages"]) for r in records),
                "real_service_calls": 0,
            }
        )
    )


if __name__ == "__main__":
    main()
