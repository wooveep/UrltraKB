"""Original classification, positive no-body proof and stop boundaries."""

import pytest
from test_pdf_recognition_workflow import admitted

from ultrakb.locks import LockCancelled
from ultrakb.recognition import RecognitionSettings, prepare_pdf, read_result
from ultrakb.recognition.ocr import GenerationProfile, OcrOutput
from ultrakb.storage.database import open_database

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("kind", "classification", "gate"),
    [
        ("scan", "scan_only", "paused_required_body_gap"),
        ("native", "mixed_or_native", "ready"),
        ("mixed", "mixed_or_native", "ready_with_gaps"),
        ("numbered_scan", "unresolved", "paused_required_body_gap"),
        ("cover_scan", "unresolved", "paused_required_body_gap"),
        ("long_cover_scan", "unresolved", "paused_required_body_gap"),
        ("two_line_cover_scan", "unresolved", "paused_required_body_gap"),
        ("hidden", "mixed_or_native", "ready"),
        ("shifted_hidden", "unresolved", "paused_required_body_gap"),
        ("bad_hidden", "unresolved", "paused_required_body_gap"),
        ("blank", "scan_only", "no_usable_content"),
    ],
)
def test_original_only_classification_never_releases_necessary_unknown_ranges(
    tmp_path, kind, classification, gate
):
    root, identity, _, revision = admitted(tmp_path, kind)
    result = prepare_pdf(root, identity, revision.revision_id, operation_id="classification")
    frozen = read_result(root, identity, result.request_id)
    assert frozen.classification == classification
    assert frozen.gate == gate
    if kind == "blank":
        assert frozen.gaps[0].basis == "pixel_blank"


def test_stopping_after_a_success_keeps_checkpoint_but_accepts_no_late_result(tmp_path):
    root, identity, _, revision = admitted(tmp_path)
    stopped = False

    def ocr(image, attempt):
        nonlocal stopped
        if attempt.page == 2:
            stopped = True
        return OcrOutput(
            text="Verified value is 17 kPa. Never reverse polarity.",
            raw=b'{"offline":true}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
            ),
        )

    with pytest.raises(LockCancelled):
        prepare_pdf(
            root,
            identity,
            revision.revision_id,
            operation_id="stop",
            ocr=ocr,
            settings=RecognitionSettings(ocr="auto"),
            cancelled=lambda: stopped,
        )
    with open_database(root, read_only=True) as db:
        assert db.connection.execute("SELECT page FROM ukb_recognition_checkpoints").fetchall() == [
            (1,)
        ]
        assert db.connection.execute(
            "SELECT manifest_digest FROM ukb_recognition_requests"
        ).fetchone() == (None,)
        assert db.connection.execute("SELECT count(*) FROM ukb_unit_revisions").fetchone() == (0,)
        assert db.connection.execute("SELECT sum(used) FROM ukb_recognition_quotas").fetchone() == (
            2,
        )


def test_recovering_an_unfrozen_cover_does_not_replace_original_classification(
    tmp_path, monkeypatch
):
    from ultrakb.recognition.store import RecognitionStore

    root, identity, _, revision = admitted(tmp_path, "two_line_cover_scan")
    freeze = RecognitionStore.freeze
    interrupted = []

    def fail_freeze(self, frozen, owner):
        interrupted.append(frozen.request_id)
        raise OSError("injected manifest failure")

    monkeypatch.setattr(RecognitionStore, "freeze", fail_freeze)
    with pytest.raises(OSError, match="injected manifest failure"):
        prepare_pdf(root, identity, revision.revision_id, operation_id="interrupted-cover")
    monkeypatch.setattr(RecognitionStore, "freeze", freeze)
    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="recover-cover",
        previous_request_id=interrupted[0],
    )
    frozen = read_result(root, identity, result.request_id)
    assert frozen.classification == "unresolved"
    assert frozen.gate == "paused_required_body_gap"
