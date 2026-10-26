"""Explicit offline CPU smoke evidence using retained generated calibration/acceptance pages."""

import argparse
import hashlib
import json
import platform
import sys
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    args.output.mkdir(parents=True)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    from recognition_fixtures import ANSWERS, make_pdf

    from ultrakb.recognition import RecognitionSettings, prepare_pdf, read_result
    from ultrakb.recognition.local import LocalOCR
    from ultrakb.storage.blobs import read_bytes
    from ultrakb.storage.catalog_store import CatalogStore
    from ultrakb.storage.coordination import storage_stage
    from ultrakb.storage.database import create_database

    adapter = LocalOCR(args.profile)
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
