"""Visual observations survive selection without becoming original quotations."""

import pytest

from ultrakb.agent.evidence_payload import project_evidence, slice_evidence
from ultrakb.agent.source_excerpts import SourceExcerpts
from ultrakb.recognition.models import Asset, Evidence, FrozenRecognition, PhysicalPage
from ultrakb.source_pages import read_page_selection

pytestmark = pytest.mark.integration


def test_visual_numbers_are_labelled_and_cannot_supply_original_excerpt_support():
    from ultrakb.recognition.projection import native_pages

    frozen = FrozenRecognition(
        request_id="1" * 32,
        source_revision_id="2" * 32,
        original_digest="a" * 64,
        policy_digest="b" * 64,
        classification="mixed_or_native",
        gate="ready",
        pages=(
            PhysicalPage(
                page=1,
                width=200,
                height=200,
                rotation=0,
                image=Asset(digest="c" * 64, media_type="image/png", byte_count=1),
                native_text="The measured value is 10 kPa.",
                native_reliable=True,
                required_body=True,
                ink_fraction=0.1,
            ),
        ),
        evidence=(
            Evidence(
                evidence_id="d" * 64,
                page=1,
                kind="native_text",
                text="The measured value is 10 kPa.",
            ),
            Evidence(
                evidence_id="e" * 64,
                page=1,
                kind="visual_description",
                region="figure:0",
                text="The dial appears to indicate 99 kPa.",
                result_digest="f" * 64,
                uncertainty=("Dial digits are unclear",),
            ),
        ),
        gaps=(),
    )
    selected = read_page_selection(native_pages(frozen, "f" * 64, "manual"))
    whole = project_evidence(selected, fits=lambda _: True)
    assert any(e["kind"] == "visual_description" for e in whole["evidence_types"])
    excerpts = SourceExcerpts([whole])
    assert any("10 kPa" in body for body in excerpts.blocks.values())
    assert all("99 kPa" not in body for body in excerpts.blocks.values())
    start = selected["content"].index("99 kPa")
    part = slice_evidence(selected, start, start + 6)
    assert part["evidence_types"][0]["kind"] == "visual_description"
    assert part["evidence_types"][0]["coverage"] == "partial"
    assert not SourceExcerpts([part]).blocks


@pytest.mark.parametrize("inside_table", [False, True])
def test_structured_ocr_preserves_tables_and_image_occurrences_together(tmp_path, inside_table):
    import hashlib

    from figure_fixtures import png_bytes
    from test_pdf_recognition_workflow import admitted

    from ultrakb.recognition import RecognitionSettings, prepare_pdf, read_result
    from ultrakb.recognition.ocr import GenerationProfile, OcrOutput
    from ultrakb.recognition.projection import native_pages

    pixels = png_bytes()
    image_path = "recognition-assets/" + hashlib.sha256(pixels).hexdigest() + ".png"
    image = "![Observed object](" + image_path + ")"
    body = "| Object | Value |\n| --- | --- |\n| Pressure | 17 kPa |\n"
    body = body + "| Diagram | " + image + " |\n" if inside_table else image + "\n\n" + body
    root, identity, _, revision = admitted(tmp_path, pages=["Readable source pressure is 17 kPa."])

    def ocr(image, attempt):
        return OcrOutput(
            text=body,
            content_format="markdown",
            raw=b'{"structured":true}',
            assets=(("figure.png", pixels, "image/png"),),
            profile=GenerationProfile(
                backend="local_light", engine="fixture", artifacts={"m": "a" * 64}
            ),
        )

    result = prepare_pdf(
        root,
        identity,
        revision.revision_id,
        operation_id="table-image",
        settings=RecognitionSettings(ocr="auto"),
        ocr=ocr,
    )
    frozen = read_result(root, identity, result.request_id)
    selected = project_evidence(
        read_page_selection(native_pages(frozen, result.manifest_digest, "scan"))
    )
    assert len(selected["native_tables"]) == 1
    assert selected["units"][0]["images"][0]["path"] == image_path
    assert "17 kPa" in selected["content"]
