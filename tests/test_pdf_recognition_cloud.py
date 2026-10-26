"""Cloud jobs use actual local HTTP, durable admission and strict page mapping."""

import pytest
from recognition_cloud_fixtures import PaddleJobs
from recognition_fixtures import make_pdf

from ultrakb.recognition import RecognitionSettings, prepare_pdf, read_result
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.database import create_database

pytestmark = pytest.mark.integration


def test_poll_retries_archive_non_json_errors_without_repeating_the_post(tmp_path):
    from ultrakb.recognition.cloud import CloudOCR
    from ultrakb.recognition.store import RecognitionStore

    root = tmp_path / "kb"
    identity = create_database(root)
    revision = CatalogStore(root, identity).admit(
        make_pdf(tmp_path / "scan.pdf", pages=["Pressure is 10 kPa."]), source_key="scan"
    )
    with PaddleJobs(
        poll_errors=[(429, b"Busy; quota=123456789.123456789"), (503, b"Try again")]
    ) as service:
        result = prepare_pdf(
            root,
            identity,
            revision.revision_id,
            operation_id="retry-poll",
            settings=RecognitionSettings(ocr="auto", route="cloud_full", max_seconds=10.0),
            ocr=CloudOCR(root, identity, endpoint=service.url + "/jobs", api_key="private-key"),
        )
        frozen = read_result(root, identity, result.request_id)
        assert frozen.gate == "ready", frozen.gaps
        assert [r[0] for r in service.requests] == ["POST", "GET", "GET", "GET", "GET"]
        captures = [
            RecognitionStore(root, identity).read_asset(result.request_id, a.digest)
            for a in frozen.assets
        ]
        assert any(b"123456789.123456789" in payload for payload in captures)


def test_cloud_content_reuses_a_fixed_result_for_the_same_pixels_in_a_new_source(tmp_path):
    from ultrakb.recognition.cloud import CloudOCR

    root = tmp_path / "kb"
    identity = create_database(root)
    catalog = CatalogStore(root, identity)
    settings = RecognitionSettings(ocr="auto", route="cloud_full", max_seconds=10.0)
    with PaddleJobs() as service:
        results = []
        for name in ("first", "second"):
            revision = catalog.admit(
                make_pdf(tmp_path / f"{name}.pdf", pages=["Pressure is 10 kPa."]),
                source_key=name,
            )
            result = prepare_pdf(
                root,
                identity,
                revision.revision_id,
                operation_id=name,
                settings=settings,
                ocr=CloudOCR(root, identity, endpoint=service.url + "/jobs", api_key="key"),
            )
            frozen = read_result(root, identity, result.request_id)
            assert frozen.source_revision_id == revision.revision_id
            assert frozen.gate == "ready"
            results.append(frozen.evidence[0].result_digest)
        assert [r[0] for r in service.requests] == ["POST", "GET", "GET"]
        assert results[0] == results[1]


def test_jobs_upload_frozen_page_bytes_and_keep_precise_business_capture(tmp_path):
    from ultrakb.recognition.cloud import CloudOCR
    from ultrakb.recognition.store import RecognitionStore

    root = tmp_path / "kb"
    identity = create_database(root)
    revision = CatalogStore(root, identity).admit(
        make_pdf(tmp_path / "scan.pdf", pages=["The pressure is 10 kPa. Do not exceed 25 C."]),
        source_key="scan",
    )
    with PaddleJobs() as service:
        adapter = CloudOCR(root, identity, endpoint=service.url + "/jobs", api_key="ocr-only-key")
        result = prepare_pdf(
            root,
            identity,
            revision.revision_id,
            operation_id="cloud-one",
            ocr=adapter,
            settings=RecognitionSettings(
                ocr="auto", route="cloud_full", max_ocr_calls=1, max_seconds=10.0
            ),
        )
        assert [r[0] for r in service.requests] == ["POST", "GET", "GET"]
        assert service.requests[0][1] == "/jobs"
        assert b"\x89PNG" in service.requests[0][3]
        assert service.requests[-1][2].get("Authorization") is None
        frozen = read_result(root, identity, result.request_id)
        assert frozen.gate == "ready", frozen.gaps
        captures = [
            RecognitionStore(root, identity).read_asset(result.request_id, a.digest)
            for a in frozen.assets
        ]
        assert any(b"123456789.1234567890123456789" in data for data in captures)
        assert all(b"ocr-only-key" not in data for data in captures)


def test_unknown_submission_is_not_automatically_reposted_or_charged_as_a_new_dispatch(tmp_path):
    from ultrakb.recognition.cloud import CloudOCR
    from ultrakb.storage.database import open_database

    root = tmp_path / "kb"
    identity = create_database(root)
    revision = CatalogStore(root, identity).admit(
        make_pdf(tmp_path / "scan.pdf", pages=["The pressure is 10 kPa."]),
        source_key="scan",
    )
    settings = RecognitionSettings(
        ocr="auto", route="cloud_full", max_ocr_calls=1, max_seconds=10.0
    )
    with PaddleJobs(unknown_post=True) as service:
        old = prepare_pdf(
            root,
            identity,
            revision.revision_id,
            operation_id="unknown-post",
            settings=settings,
            ocr=CloudOCR(root, identity, endpoint=service.url + "/jobs", api_key="key"),
        )
        new = prepare_pdf(
            root,
            identity,
            revision.revision_id,
            operation_id="continue-unknown",
            settings=settings,
            previous_request_id=old.request_id,
            ocr=CloudOCR(
                root,
                identity,
                endpoint=service.url + "/jobs",
                api_key="key",
                previous_request_id=old.request_id,
            ),
        )
        assert len(service.requests) == 1
        assert read_result(root, identity, new.request_id).gate == "paused_required_body_gap"
        for ordinal in range(3, 6):
            new = prepare_pdf(
                root,
                identity,
                revision.revision_id,
                operation_id=f"continue-unknown-{ordinal}",
                settings=settings,
                previous_request_id=new.request_id,
                ocr=CloudOCR(
                    root,
                    identity,
                    endpoint=service.url + "/jobs",
                    api_key="key",
                    previous_request_id=new.request_id,
                ),
            )
            assert len(service.requests) == 1, "Unknown POST must survive every continuation"
        with open_database(root, read_only=True) as db:
            assert db.connection.execute(
                "SELECT sum(used) FROM ukb_recognition_quotas"
            ).fetchone() == (1,)


def test_known_done_job_retries_download_without_uploading_again(tmp_path):
    from ultrakb.recognition.cloud import CloudOCR
    from ultrakb.storage.database import open_database

    root = tmp_path / "kb"
    identity = create_database(root)
    revision = CatalogStore(root, identity).admit(
        make_pdf(tmp_path / "scan.pdf", pages=["The pressure is 10 kPa."]),
        source_key="scan",
    )
    settings = RecognitionSettings(
        ocr="auto", route="cloud_full", max_ocr_calls=1, max_seconds=10.0
    )
    with PaddleJobs(broken_download_once=True) as service:
        old = prepare_pdf(
            root,
            identity,
            revision.revision_id,
            operation_id="missing-download",
            settings=settings,
            ocr=CloudOCR(root, identity, endpoint=service.url + "/jobs", api_key="key"),
        )
        assert read_result(root, identity, old.request_id).gate == "paused_required_body_gap"
        new = prepare_pdf(
            root,
            identity,
            revision.revision_id,
            operation_id="resume-download",
            settings=settings,
            previous_request_id=old.request_id,
            ocr=CloudOCR(
                root,
                identity,
                endpoint=service.url + "/jobs",
                api_key="key",
                previous_request_id=old.request_id,
            ),
        )
        assert [r[0] for r in service.requests] == ["POST", "GET", "GET", "GET", "GET"]
        assert read_result(root, identity, new.request_id).gate == "ready"
        with open_database(root, read_only=True) as db:
            assert db.connection.execute(
                "SELECT sum(used) FROM ukb_recognition_quotas"
            ).fetchone() == (1,)
