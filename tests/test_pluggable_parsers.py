"""Tests for pluggable layered DocumentParser providers and ParserRegistry."""

from __future__ import annotations

import base64
import json
import zipfile
from pathlib import Path

import httpx
import openpyxl
import pymupdf
import pytest

from ultrakb.parsing import (
    BuiltinLightParser,
    DoclingServeParser,
    DocumentParser,
    LayoutMode,
    LocalLibreOfficeParser,
    MinerUApiParser,
    ParsedDocument,
    ParseOptions,
    ParserCapabilities,
    ParserConfig,
    ParserRegistry,
    ProviderHealth,
    VlmOcrParser,
    create_default_parser_registry,
)
from ultrakb.validation_policy import ValidationMode, ValidationSeverity

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAADUlEQVR4nGP4z8BAEmIY1TdqEQYAAABJRU5ErkJggg=="
)


def _create_sample_pdf(path: Path, *, with_image: bool = False) -> Path:
    doc = pymupdf.open()
    page1 = doc.new_page()
    page1.insert_text((72, 72), "Main Architecture Title", fontsize=22)
    page1.insert_text((72, 120), "This is body text on page one for testing.", fontsize=11)
    if with_image:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 64, 64), 0)
        pix.set_rect(pix.irect, (40, 120, 200))
        page1.insert_image(pymupdf.Rect(72, 160, 180, 268), pixmap=pix)
    page2 = doc.new_page()
    page2.insert_text((72, 72), "Second Page Section", fontsize=16)
    page2.insert_text((72, 110), "Additional body text on page two.", fontsize=11)
    doc.save(str(path))
    doc.close()
    return path


def _create_scan_only_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 64, 64), 0)
    pix.set_rect(pix.irect, (180, 180, 180))
    page.insert_image(pymupdf.Rect(72, 72, 200, 200), pixmap=pix)
    doc.save(str(path))
    doc.close()
    return path


def _create_minimal_docx(path: Path) -> Path:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>Hello from DOCX Parser Test</w:t></w:r></w:p></w:body>"
        "</w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document_xml)
        zf.writestr("word/media/image1.png", _TINY_PNG)
    return path


@pytest.mark.unit
def test_builtin_light_pdf_structure_and_assets(tmp_path: Path):
    pdf = _create_sample_pdf(tmp_path / "arch.pdf", with_image=True)
    asset_dir = tmp_path / "assets"
    parser = BuiltinLightParser()
    assert isinstance(parser, DocumentParser)

    result = parser.parse(pdf, options=ParseOptions(asset_output_dir=asset_dir))
    assert result.provider_id == "builtin_light"
    assert result.layout_mode is LayoutMode.FIXED_LAYOUT
    assert len(result.pages) == 2
    assert "# Main Architecture Title" in result.pages[0].markdown
    assert "body text on page one" in result.pages[0].text
    assert len(result.assets) == 1
    assert result.assets[0].storage_path is not None and result.assets[0].storage_path.is_file()

    # Respects max_pages
    sliced = parser.parse(pdf, options=ParseOptions(max_pages=1))
    assert len(sliced.pages) == 1


@pytest.mark.unit
def test_builtin_light_scan_only_pdf_returns_retained_only(tmp_path: Path):
    pdf = _create_scan_only_pdf(tmp_path / "scan.pdf")
    parser = BuiltinLightParser()
    result = parser.parse(pdf, options=ParseOptions())
    assert result.layout_mode is LayoutMode.RETAINED_ONLY
    assert any(d.code == "pdf_scan_only_no_ocr" for d in result.diagnostics)
    assert any(
        d.recoverable and d.suggested_action == "configure_parser" for d in result.diagnostics
    )


@pytest.mark.unit
def test_builtin_light_docx_xlsx_html_and_encoding_fallback(tmp_path: Path):
    parser = BuiltinLightParser()

    # DOCX with embedded media
    docx_path = _create_minimal_docx(tmp_path / "sample.docx")
    docx_res = parser.parse(docx_path, options=ParseOptions(asset_output_dir=tmp_path / "docx-img"))
    assert "Hello from DOCX Parser Test" in docx_res.markdown
    assert len(docx_res.assets) >= 1

    # XLSX
    xlsx_path = tmp_path / "sheet.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Metrics"
    ws.append(["Name", "Value"])
    ws.append(["Latency", "12ms"])
    wb.save(xlsx_path)
    wb.close()
    xlsx_res = parser.parse(xlsx_path, options=ParseOptions())
    assert "Latency" in xlsx_res.markdown

    # HTML with GB18030 encoding + script removal + base64 image
    html_path = tmp_path / "page.html"
    img_b64 = base64.b64encode(_TINY_PNG).decode("ascii")
    html_src = (
        "<html><body><script>alert(1)</script><h1>中文标题</h1>"
        f'<p>正文内容</p><img alt="pic" src="data:image/png;base64,{img_b64}"/></body></html>'
    )
    html_path.write_bytes(html_src.encode("gb18030"))
    html_res = parser.parse(html_path, options=ParseOptions())
    assert "中文标题" in html_res.markdown
    assert "alert(1)" not in html_res.markdown
    assert any(d.code == "text_encoding_fallback" for d in html_res.diagnostics)

    # Lossy bytes in lenient vs strict
    bad_txt = tmp_path / "lossy.txt"
    bad_txt.write_bytes(b"hello \xff\xfe\xfd world")
    lenient_res = parser.parse(
        bad_txt, options=ParseOptions(validation_mode=ValidationMode.LENIENT)
    )
    assert "hello" in lenient_res.markdown
    assert any(d.code == "text_encoding_lossy_replace" for d in lenient_res.diagnostics)
    with pytest.raises(ValueError):
        parser.parse(bad_txt, options=ParseOptions(validation_mode=ValidationMode.STRICT))


@pytest.mark.unit
def test_libreoffice_provider_fallback_when_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(
        "ultrakb.parsing.libreoffice_provider.detect_libreoffice_binary", lambda _p=None: None
    )
    docx_path = _create_minimal_docx(tmp_path / "fallback.docx")

    provider = LocalLibreOfficeParser()
    ok, reason = provider.is_available(ParserConfig(provider_id="local_libreoffice"))
    assert ok is False and reason

    # Direct provider call surfaces explicit failure instead of silently falling back
    with pytest.raises(RuntimeError):
        provider.parse(docx_path, options=ParseOptions())

    # ParserRegistry handles unified fallback along the candidate chain
    registry = ParserRegistry(preferred_provider="local_libreoffice")
    registry.register(BuiltinLightParser())
    registry.register(provider)
    result = registry.parse(docx_path, options=ParseOptions(preferred_provider="local_libreoffice"))
    assert result.provider_id == "builtin_light"
    assert "Hello from DOCX Parser Test" in result.markdown
    assert any(
        d.code == "parser_fallback_builtin_light" and d.severity is ValidationSeverity.AUTO_REPAIRED
        for d in result.diagnostics
    )


@pytest.mark.unit
@pytest.mark.parametrize("mode", [ValidationMode.LENIENT, ValidationMode.STRICT])
def test_explicit_parser_failure_never_calls_a_different_remote_provider(tmp_path, mode):
    pdf = _create_sample_pdf(tmp_path / "retained.pdf")
    requests = []

    def unavailable(request):
        requests.append("docling")
        raise httpx.ReadTimeout("synthetic timeout", request=request)

    def unrelated(request):
        requests.append("mineru")
        return httpx.Response(200, json={"markdown": "Unselected service"})

    registry = ParserRegistry()
    registry.register(BuiltinLightParser())
    for cls, provider_id, handler in (
        (DoclingServeParser, "docling_serve", unavailable),
        (MinerUApiParser, "mineru_api", unrelated),
    ):
        config = ParserConfig(provider_id=provider_id, endpoint="http://127.0.0.1:18081")
        registry.register(cls(config=config, transport=httpx.MockTransport(handler)), config)

    options = ParseOptions(preferred_provider="docling_serve", validation_mode=mode)
    if mode is ValidationMode.STRICT:
        with pytest.raises(RuntimeError, match="synthetic timeout"):
            registry.parse(pdf, options=options)
    else:
        parsed = registry.parse(pdf, options=options)
        assert parsed.provider_id == "builtin_light"
        assert parsed.metadata["fallback_from"] == "docling_serve"
    assert requests == ["docling"]


@pytest.mark.unit
def test_external_http_providers_parse_probe_and_fallback(tmp_path: Path):
    pdf = _create_sample_pdf(tmp_path / "paper.pdf")

    # 1. MinerUApiParser
    def mineru_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == "Bearer mineru-key"
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "version": "1.2.3"})
        if request.url.path == "/api/v1/parse":
            return httpx.Response(
                200,
                json={
                    "markdown": "# Parsed By MinerU",
                    "pages": [{"page_number": 1, "markdown": "# Parsed By MinerU"}],
                },
            )
        return httpx.Response(404)

    mineru = MinerUApiParser(
        config=ParserConfig(
            provider_id="mineru_api",
            endpoint="http://127.0.0.1:18081",
            api_key="mineru-key",
        ),
        transport=httpx.MockTransport(mineru_handler),
    )
    status = mineru.probe()
    assert status.available is True
    assert status.health is ProviderHealth.AVAILABLE
    assert status.version == "1.2.3"
    m_doc = mineru.parse(pdf, options=ParseOptions())
    assert m_doc.provider_id == "mineru_api"
    assert "Parsed By MinerU" in m_doc.markdown

    # 2. DoclingServeParser
    def docling_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/v1/convert/file":
            return httpx.Response(200, json={"document": {"md_content": "# Docling Markdown"}})
        return httpx.Response(404)

    docling = DoclingServeParser(
        config=ParserConfig(provider_id="docling_serve", endpoint="http://127.0.0.1:18082"),
        transport=httpx.MockTransport(docling_handler),
    )
    assert docling.probe().available is True
    d_doc = docling.parse(pdf, options=ParseOptions())
    assert d_doc.provider_id == "docling_serve"
    assert "Docling Markdown" in d_doc.markdown

    # 3. VlmOcrParser success & server-500 fallback
    def vlm_ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen-vl-ocr"}]})
        if request.url.path == "/v1/chat/completions":
            body = json.loads(request.read().decode("utf-8"))
            assert body["model"] == "qwen-vl-ocr"
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "OCR Transcribed Text"}}]},
            )
        return httpx.Response(404)

    vlm = VlmOcrParser(
        config=ParserConfig(
            provider_id="vlm_ocr",
            endpoint="http://127.0.0.1:18083",
            model="qwen-vl-ocr",
        ),
        transport=httpx.MockTransport(vlm_ok_handler),
    )
    assert vlm.probe().available is True
    v_doc = vlm.parse(pdf, options=ParseOptions(max_pages=1))
    assert v_doc.provider_id == "vlm_ocr"
    assert v_doc.pages[0].ocr_applied is True
    assert "OCR Transcribed Text" in v_doc.markdown

    # Direct external failure raises; ParserRegistry chains & auto-degrades to builtin_light
    failing_vlm_cfg = ParserConfig(provider_id="vlm_ocr", endpoint="http://127.0.0.1:18083")
    failing_vlm = VlmOcrParser(
        config=failing_vlm_cfg,
        transport=httpx.MockTransport(lambda _req: httpx.Response(503, text="overloaded")),
    )
    assert failing_vlm.probe().available is False
    with pytest.raises(RuntimeError):
        failing_vlm.parse(pdf, options=ParseOptions())

    reg = ParserRegistry(preferred_provider="vlm_ocr")
    reg.register(BuiltinLightParser())
    reg.register(failing_vlm, failing_vlm_cfg)
    fb_doc = reg.parse(pdf, options=ParseOptions(preferred_provider="vlm_ocr"))
    assert fb_doc.provider_id == "builtin_light"
    assert any(
        d.code == "parser_fallback_builtin_light" and d.severity is ValidationSeverity.AUTO_REPAIRED
        for d in fb_doc.diagnostics
    )


@pytest.mark.unit
def test_parser_registry_routes_and_never_blocks_on_enhanced_crash(tmp_path: Path):
    pdf = _create_sample_pdf(tmp_path / "doc.pdf")

    class ExplodingParser:
        capabilities = ParserCapabilities(
            provider_id="mineru_api",
            extensions=(".pdf",),
            supports_layout_pdf=True,
            supports_ocr=True,
            requires_network=True,
            priority=99,
        )

        def is_available(self, config: ParserConfig) -> tuple[bool, str | None]:
            return True, None

        def parse(self, source_path: Path, *, options: ParseOptions) -> ParsedDocument:
            raise RuntimeError("remote service exploded")

    registry = ParserRegistry(preferred_provider="mineru_api")
    registry.register(BuiltinLightParser())
    registry.register(ExplodingParser())

    doc = registry.parse(pdf, options=ParseOptions(preferred_provider="mineru_api"))
    assert doc.provider_id == "builtin_light"
    assert "Main Architecture Title" in doc.markdown
    assert any(
        d.code == "parser_fallback_builtin_light" and d.severity is ValidationSeverity.AUTO_REPAIRED
        for d in doc.diagnostics
    )

    default_reg = create_default_parser_registry()
    statuses = default_reg.probe_all(active_network_probe=False)
    assert any(s.provider_id == "builtin_light" and s.available for s in statuses)
