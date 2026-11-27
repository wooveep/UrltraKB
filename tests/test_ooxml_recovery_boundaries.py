import io
from zipfile import ZipFile

import pytest
from openpyxl import Workbook

pytestmark = pytest.mark.integration


def test_corrupt_host_content_types_does_not_hide_complete_embedding(
    kb_dir, writer_document, physical_pdf, pending_processing_context
):
    from native_catalog_fixtures import list_sources
    from processing_fixtures import finish_recovered_sources

    from ultrakb.application.documents import import_document
    from ultrakb.documents import read_document_source

    with ZipFile(writer_document) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    parts["[Content_Types].xml"] = b"<Types broken"
    parts["word/embeddings/valid.pdf"] = physical_pdf.read_bytes()
    with ZipFile(writer_document, "w") as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    parent = import_document(kb_dir, writer_document, context=pending_processing_context)
    assert parent.status == "blocked" and parent.source_id is not None, parent
    result = finish_recovered_sources(kb_dir, parent.source_id, pending_processing_context)
    children = [s for s in list_sources(kb_dir) if s.source_id != parent.source_id]
    assert len(children) == 1, result
    assert read_document_source(kb_dir, children[0].source_id)["status"] == "completed"


def test_content_type_default_has_no_phantom_object(
    kb_dir, writer_document, processing_only, pending_processing_context
):
    from ultrakb.application.pending import pending_status, process_pending

    raw = writer_document.read_bytes()
    workbook = Workbook()
    workbook.active["A1"] = "Chart evidence"
    data = io.BytesIO()
    workbook.save(data)
    with ZipFile(io.BytesIO(raw)) as original:
        parts = {name: original.read(name) for name in original.namelist()}
    types_xml = parts["[Content_Types].xml"].decode()
    types_xml = types_xml.replace(
        "</Types>",
        '<Default Extension="xlsx" ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.sheet"/></Types>',
    )
    parts["[Content_Types].xml"] = types_xml.encode()
    parts["custom/chart.xlsx"] = data.getvalue()
    with ZipFile(writer_document, "w") as package:
        for name, payload in parts.items():
            package.writestr(name, payload)
    processing_only(writer_document)
    process_pending(kb_dir, max_jobs=1, context=pending_processing_context)
    checkpoints = pending_status(kb_dir)["checkpoints"]
    assert all(item["object_key"] for item in checkpoints), checkpoints
    assert pending_processing_context.executor.calls == 0
