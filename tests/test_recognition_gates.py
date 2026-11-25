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


@pytest.mark.parametrize("tail_kind", ["unreadable", "sheared"])
def test_a_frozen_unreadable_tail_keeps_the_whole_scan_paused(tmp_path, tail_kind):
    import pymupdf
    from recognition_fixtures import make_pdf

    from ultrakb.storage.catalog_store import CatalogStore
    from ultrakb.storage.database import create_database

    clear = make_pdf(
        tmp_path / "clear.pdf", pages=["Verified pressure is 17 kPa. Never reverse leads."]
    )
    tail = (
        make_pdf(tmp_path / "unreadable.pdf", "unreadable", split="acceptance")
        if tail_kind == "unreadable"
        else _sheared_image_pdf(tmp_path / "sheared.pdf", "400 400 400 405 -100 0")
    )
    combined = tmp_path / "combined.pdf"
    with pymupdf.open(clear) as document, pymupdf.open(tail) as last:
        document.insert_pdf(last)
        document.save(combined)
    root = tmp_path / "kb"
    identity = create_database(root)
    revision = CatalogStore(root, identity).admit(combined, source_key="scan")
    calls = []

    def ocr(image, attempt):
        calls.append(attempt.page)
        return OcrOutput(
            text="Verified pressure is 17 kPa. Never reverse leads." if attempt.page == 1 else "",
            raw=b'{"offline":true}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
            ),
        )

    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="unreadable-tail",
        settings=RecognitionSettings(ocr="auto"),
        ocr=ocr,
    )
    frozen = read_result(root, identity, result.request_id)
    assert frozen.classification == "scan_only"
    assert frozen.gate == "paused_required_body_gap"
    assert calls == [1, 2]
    assert frozen.pages[1].required_body and frozen.pages[1].no_body_basis is None
    assert any(g.page == 2 and g.required and g.status == "unverified" for g in frozen.gaps)


@pytest.mark.parametrize("color", [(240 / 255,) * 3, (1, 1, 254 / 255), (0, 0, 0)])
def test_faint_or_small_original_marks_are_not_a_complete_blank_proof(tmp_path, color):
    import pymupdf

    from ultrakb.storage.catalog_store import CatalogStore
    from ultrakb.storage.database import create_database

    path = tmp_path / "marked.pdf"
    with pymupdf.open() as document:
        page = document.new_page(width=595, height=842)
        page.draw_rect((70, 80, 75, 85), fill=color, color=None)
        document.save(path)
    root = tmp_path / "kb"
    identity = create_database(root)
    revision = CatalogStore(root, identity).admit(path, source_key="marked")
    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="marked",
        settings=RecognitionSettings(blank_ink_fraction=0.001),
    )
    frozen = read_result(root, identity, result.request_id)
    assert frozen.gate == "paused_required_body_gap"
    assert frozen.pages[0].required_body and frozen.pages[0].no_body_basis is None


def _sheared_image_pdf(path, transform):
    import pymupdf

    source = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 32, 32), False)
    source.clear_with(255)
    source.set_pixel(16, 16, (0, 0, 0))
    with pymupdf.open() as document:
        page = document.new_page(width=595, height=842)
        page.insert_image((100, 100, 200, 200), stream=source.tobytes("png"))
        document.update_stream(
            page.get_contents()[0], f"q {transform} cm /fzImg0 Do Q".encode("ascii")
        )
        # Both transformed edge lengths exceed the source resolution, but their
        # nearly parallel directions still collapse the original black pixel.
        assert min(page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5)).samples) == 255
        assert min(page.get_pixmap(matrix=pymupdf.Matrix(3, 3)).samples) == 0
        document.save(path)
    return path


def test_sheared_image_cannot_hide_original_marks_in_a_blank_proof(tmp_path):
    from ultrakb.storage.catalog_store import CatalogStore
    from ultrakb.storage.database import create_database

    path = _sheared_image_pdf(tmp_path / "sheared.pdf", "100 0 100 10 100 500")
    root = tmp_path / "kb"
    identity = create_database(root)
    revision = CatalogStore(root, identity).admit(path, source_key="sheared")
    calls = []

    def ocr(image, attempt):
        calls.append(attempt.page)
        return OcrOutput(
            text="",
            raw=b'{"offline":true}',
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
            ),
        )

    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="sheared",
        settings=RecognitionSettings(ocr="auto"),
        ocr=ocr,
    )
    frozen = read_result(root, identity, result.request_id)
    assert 1 in calls
    assert frozen.pages[0].required_body and frozen.pages[0].no_body_basis is None
    assert frozen.gate == "paused_required_body_gap"


def test_cover_image_plus_short_block_native_manual_classifies_as_mixed_or_native(tmp_path):
    """Word/WPS-style manuals with an illustrated cover and short body blocks are native PDFs."""
    import pymupdf

    from ultrakb.storage.catalog_store import CatalogStore
    from ultrakb.storage.database import create_database

    pdf_path = tmp_path / "manual_with_cover.pdf"
    cover_img = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 200, 280), False)
    cover_img.clear_with(210)
    with pymupdf.open() as document:
        p1 = document.new_page(width=595, height=842)
        p1.insert_image(p1.rect, stream=cover_img.tobytes("png"))
        p1.insert_text((60, 140), "WinStack Best Practices Guide", fontsize=22)

        p2 = document.new_page(width=595, height=842)
        lines = [
            "1. System Architecture Overview.",
            "Configure redundant management nodes across separate racks for high availability.",
            "2. Storage Pool Guidelines.",
            "Use NVMe cache tiers with dual 25GbE storage networks for consistent latency.",
            "3. Compute Host Tuning.",
            "Enable NUMA pinning and hugepages before deploying latency-sensitive workloads.",
        ]
        for idx, line in enumerate(lines):
            p2.insert_text((50, 140 + idx * 42), line, fontsize=11)
        document.save(pdf_path)

    root = tmp_path / "kb"
    identity = create_database(root)
    revision = CatalogStore(root, identity).admit(pdf_path, source_key="manual_with_cover")
    result = prepare_pdf(root, identity, revision.revision_id, operation_id="manual-cover")
    frozen = read_result(root, identity, result.request_id)
    assert frozen.classification == "mixed_or_native"
    assert frozen.gate in {"ready", "ready_with_gaps"}
