"""Exercise Office document conversion helpers against real sample fixtures."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from zipfile import ZipFile


def verify_office_conversions(kb: Path, root: Path) -> list[str]:
    """Use the real shared converter, including slide ordinals and speaker notes."""
    import pymupdf

    from ultrakb.locks import kb_ingest_lock
    from ultrakb.office.convert import convert_office

    source = root / "bundled-office.docx"
    with ZipFile(source, "w") as document:
        document.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.wordprocessingml.document.main+xml"/></Types>',
        )
        document.writestr(
            "_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/officeDocument" Target="word/document.xml"/>'
            if False
            else '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
            'relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>",
        )
        document.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Bundled Office acceptance.</w:t></w:r></w:p></w:body>"
            "</w:document>",
        )
    pdf = root / "bundled-office.pdf"
    with kb_ingest_lock(kb / ".ultrakb"):
        convert_office(kb, source, pdf, check_stop=lambda: None)
    with pymupdf.open(pdf) as document:
        assert document.page_count == 1
        assert "Bundled Office acceptance." in document[0].get_text()
    checks = ["bundled Office/Python/UNO converts DOCX to readable PDF"]
    fixtures = Path(__file__).parent / "fixtures/office-check"
    for name in ("writer.doc", "slides.ppt", "slides.pptx"):
        source = root / name
        shutil.copyfile(fixtures / name, source)
        pdf = root / (name + ".pdf")
        with kb_ingest_lock(kb / ".ultrakb"):
            receipt = convert_office(kb, source, pdf, check_stop=lambda: None)
        with pymupdf.open(pdf) as document:
            assert document.page_count == 3
            marker = "First section hello" if name.endswith(".doc") else "Alpha visible slide"
            assert marker in document[0].get_text()
            if name.startswith("slides."):
                assert "HIDDEN_SLIDE_BODY" in document[1].get_text()
                details = json.loads(receipt.read_text("utf-8"))
                assert [slide["hidden"] for slide in details["slides"]] == [False, True, False]
                assert "rotate key every 90 days" in details["slides"][0]["notes"]
                assert details["slides"][2]["notes"] == "Notes-only page evidence."
        checks.append(
            f"bundled Office converts {source.suffix.upper()} with physical pages and notes"
        )
    return checks
