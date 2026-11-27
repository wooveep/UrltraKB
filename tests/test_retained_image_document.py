"""A document without usable native text remains readable without model work."""

import io

import pymupdf
import pytest
from native_catalog_fixtures import original_bytes, published_files, retained_image_bytes
from PIL import Image
from processing_fixtures import source_processing_context

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("entrypoint", ["shared", "cli", "http", "desktop"])
def test_scan_only_pdf_is_retained_without_knowledge_or_model_sends(
    kb_dir, monkeypatch, entrypoint
):
    from ultrakb.application.documents import import_document

    data = io.BytesIO()
    Image.new("RGB", (100, 100), "green").save(data, format="PNG")
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_image(pymupdf.Rect(0, 0, 400, 400), stream=data.getvalue())
    source = kb_dir / "scan.pdf"
    pdf.save(source)
    pdf.close()
    if entrypoint == "shared":
        result = import_document(kb_dir, source, context=source_processing_context())
        assert result.status == "added" and result.units[0].status == "retained_only", result
        assert "资料已保存，未生成知识" in result.message
    elif entrypoint == "cli":
        from click.testing import CliRunner

        from ultrakb.cli import cli

        result = CliRunner().invoke(cli, ["--kb-dir", str(kb_dir), "add", str(source)])
        assert result.exception is None, result.output
        assert "资料已保存，未生成知识" in result.output
    elif entrypoint == "http":
        from fastapi.testclient import TestClient

        from ultrakb.api import create_app

        monkeypatch.setenv("ULTRAKB_KB_ROOT", str(kb_dir.parent))
        monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
        with TestClient(create_app()) as client:
            response = client.post(
                "/api/v1/add",
                data={"kb": kb_dir.name, "stream": "false"},
                files=[("files", ("scan.pdf", source.read_bytes(), "application/pdf"))],
            )
            assert response.status_code == 200, response.text
            assert "资料已保存，未生成知识" in response.text
    else:
        from ultrakb.runtime.requests import ImportFile
        from ultrakb.runtime.tasks import TaskManager

        manager = TaskManager(history_dir=kb_dir / "task-history")
        try:
            task = manager.submit(kb_dir, [ImportFile(str(source))])
            result = manager.wait(task, timeout=20)
            assert result.results[0].status == "completed"
        finally:
            manager.shutdown(stop=True)
            assert manager.join(10)
    from native_catalog_fixtures import list_source_units, list_sources

    from ultrakb.documents import read_document_source

    admitted = list_sources(kb_dir)[0]
    assert original_bytes(kb_dir, admitted.revision_id) == source.read_bytes()
    [target] = list_source_units(kb_dir, admitted.source_id)
    assert read_document_source(kb_dir, admitted.source_id) is None
    viewed = read_document_source(
        kb_dir, admitted.source_id, unit_revision_id=target.unit_revision_id, pages="1"
    )
    assert viewed["status"] == "retained_without_knowledge"
    assert viewed["knowledge_revision_id"] is None and not viewed["retention"]["observed_blank"]
    [page] = viewed["units"]
    assert page["page"] == 1
    [image] = page["images"]
    assert retained_image_bytes(kb_dir, viewed, image["path"]).startswith(b"\x89PNG\r\n\x1a\n")
    assert not any(path.startswith("summaries/") for path in published_files(kb_dir))


def test_retained_processing_preserves_prior_assets_when_resource_policy_changes(
    kb_dir, monkeypatch
):
    from figure_fixtures import png_bytes
    from native_catalog_fixtures import processing_snapshot

    from ultrakb.application.documents import import_document
    from ultrakb.application.reprocessing import preview_reprocessing, reprocess_source
    from ultrakb.application.settings import apply_kb_config_patch
    from ultrakb.application.settings_data import KbConfigPatchRequest
    from ultrakb.documents import read_document_source
    from ultrakb.markdown_images import image_references

    fetched = []

    def fetch(request, **kwargs):
        fetched.append(request.full_url)
        response = io.BytesIO(png_bytes("blue"))
        response.headers = {"Content-Type": "image/png"}
        return response

    monkeypatch.setattr("urllib.request.urlopen", fetch)
    source = kb_dir / "remote-only.html"
    source.write_text('<img src="https://example.test/figure.png" alt="Diagram">')
    first = import_document(kb_dir, source, download_remote_assets=False)
    assert first.status == "blocked" and not fetched, first
    old = processing_snapshot(kb_dir, [first.units[0].target_revision_id])
    apply_kb_config_patch(
        kb_dir, KbConfigPatchRequest(kb=str(kb_dir), config={"download_remote_assets": True})
    )
    preview = preview_reprocessing(kb_dir, first.source_id)
    assert preview["status"] == "ready", preview
    second = reprocess_source(kb_dir, first.source_id, version=preview["version"])
    assert second.status == "blocked" and second.source_id == first.source_id, second
    assert first.source_revision_id == second.source_revision_id
    assert original_bytes(kb_dir, second.source_revision_id) == source.read_bytes()
    assert first.units[0].target_revision_id != second.units[0].target_revision_id
    assert processing_snapshot(kb_dir, old) == old
    viewed = read_document_source(
        kb_dir, first.source_id, unit_revision_id=second.units[0].target_revision_id
    )
    assert len(image_references(viewed["content"])) == 1
    assert fetched == ["https://example.test/figure.png"]
    third = reprocess_source(kb_dir, first.source_id, version=preview["version"])
    assert third.units[0].target_revision_id == second.units[0].target_revision_id
    assert fetched == ["https://example.test/figure.png"]
    source.write_text('<img src="https://example.test/figure.png" alt="Updated diagram">')
    fourth = import_document(kb_dir, source, download_remote_assets=True)
    assert fourth.source_revision_id != first.source_revision_id
    historical = read_document_source(
        kb_dir, first.source_id, unit_revision_id=second.units[0].target_revision_id
    )
    assert len(image_references(historical["content"])) == 1
    assert historical["unit_revision_id"] == second.units[0].target_revision_id
    assert processing_snapshot(kb_dir, old) == old


@pytest.mark.parametrize("suffix", [".md", ".html"])
def test_image_only_markup_retains_pixels_without_model_work(kb_dir, suffix):
    from ultrakb.application.documents import import_document
    from ultrakb.documents import read_document_source
    from ultrakb.markdown_images import image_references

    source = kb_dir / f"diagram{suffix}"
    Image.new("RGB", (100, 100), "blue").save(kb_dir / "diagram.png")
    source.write_text(
        "![diagram](diagram.png)\n" if suffix == ".md" else '<img src="diagram.png" alt="diagram">'
    )
    result = import_document(kb_dir, source, context=source_processing_context())
    assert result.status == "blocked", result.message
    viewed = read_document_source(
        kb_dir, result.source_id, unit_revision_id=result.units[0].target_revision_id
    )
    refs = image_references(viewed["content"])
    assert len(refs) == 1
    [asset] = viewed["images"]
    with Image.open(io.BytesIO(retained_image_bytes(kb_dir, viewed, asset["path"]))) as image:
        assert image.getpixel((0, 0)) == (0, 0, 255)
    assert viewed["knowledge_revision_id"] is None
    assert not any(path.startswith("summaries/") for path in published_files(kb_dir))


def test_retention_keeps_remote_asset_policy(kb_dir, monkeypatch):
    from figure_fixtures import png_bytes

    from ultrakb.application.documents import import_document
    from ultrakb.documents import read_document_source
    from ultrakb.markdown_images import image_references

    fetched = []

    def fetch(request, **kwargs):
        fetched.append(request.full_url)
        result = io.BytesIO(png_bytes("blue"))
        result.headers = {"Content-Type": "image/png"}
        return result

    monkeypatch.setattr("urllib.request.urlopen", fetch)
    source = kb_dir / "versioned.html"
    source.write_text('<img src="https://example.test/figure.png" alt="Diagram">')
    result = import_document(
        kb_dir,
        source,
        download_remote_assets=True,
    )
    assert result.status == "blocked", result.message
    viewed = read_document_source(
        kb_dir, result.source_id, unit_revision_id=result.units[0].target_revision_id
    )
    assert viewed["view_id"] == "legacy"
    assert "version_metadata" not in viewed
    assert fetched == ["https://example.test/figure.png"]
    assert len(image_references(viewed["content"])) == 1


@pytest.mark.parametrize("format", ["md", "pdf"])
def test_image_only_replacement_keeps_previous_success_and_explicit_new_original(kb_dir, format):
    from native_catalog_fixtures import publication
    from publication_fixtures import publish_document, write_rule_pdf

    from ultrakb.application.documents import import_document
    from ultrakb.application.views import published_scope
    from ultrakb.config import LlmCredentialBundle
    from ultrakb.documents import read_document_source

    source = kb_dir / f"guide.{format}"
    diagram = kb_dir / "diagram.png"
    Image.new("RGB", (32, 32), "blue").save(diagram)
    if format == "md":
        source.write_text("# Setup\nDisconnect before service.\n![Figure](diagram.png)")
    else:
        write_rule_pdf(source, "Disconnect before service.")
    first = publish_document(kb_dir, source, None, bundle=LlmCredentialBundle())
    assert first.status == "added", first.message
    head = publication(kb_dir)
    summary = f"summaries/{first.units[0].doc_name}.md"
    previous = published_scope(kb_dir).knowledge.read(summary)
    if format == "md":
        source.write_text("![Figure](diagram.png)")
    else:
        with pymupdf.open() as pdf:
            pdf.new_page().insert_image(pymupdf.Rect(0, 0, 400, 400), filename=str(diagram))
            source.write_bytes(pdf.tobytes())
    replacement = import_document(kb_dir, source)
    assert replacement.status == ("blocked" if format == "md" else "added"), replacement
    assert replacement.source_id == first.source_id
    assert replacement.units[0].successful_revision_id == first.units[0].successful_revision_id
    assert replacement.units[0].successful_source_revision_id == first.source_revision_id
    assert publication(kb_dir).revision_id == head.revision_id
    assert published_scope(kb_dir).knowledge.read(summary) == previous
    assert "Disconnect" in read_document_source(kb_dir, first.source_id)["content"]
    latest = read_document_source(
        kb_dir, first.source_id, unit_revision_id=replacement.units[0].target_revision_id
    )
    assert latest["status"] == "retained_without_knowledge" and latest["images"]
