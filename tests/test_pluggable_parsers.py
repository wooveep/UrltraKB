"""Tests for pluggable layered DocumentParser providers and ParserRegistry."""

from __future__ import annotations

import base64
import json
import zipfile
from dataclasses import replace
from pathlib import Path

import httpx
import openpyxl
import pymupdf
import pytest

from ultrakb.parsing import (
    BuiltinLightParser,
    DocumentParser,
    LayoutMode,
    LocalLibreOfficeParser,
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


@pytest.mark.integration
def test_parser_probe_and_execution_use_the_same_effective_config(kb_dir, monkeypatch):
    from ultrakb import config
    from ultrakb.config_snapshot import read_snapshot

    config.save_global_config(
        {
            "parser_provider": "vlm_ocr",
            "office_runtime_path": "/global/soffice",
            "office_timeout_seconds": 37,
            "parser_providers": {"vlm_ocr": {"enabled": False}},
        }
    )
    path = kb_dir / ".ultrakb/config.yaml"
    config.save_config(
        path,
        config.load_config(path)
        | {
            "parser_provider": None,
            "office_runtime_path": "/kb/soffice",
            "office_timeout_seconds": 23,
            "parser_providers": {"vlm_ocr": None},
        },
    )
    monkeypatch.delenv("ULTRAKB_VLM_OCR_ENDPOINT", raising=False)
    endpoint = "http://127.0.0.1:18083"
    (kb_dir / ".env").write_text(f"ULTRAKB_VLM_OCR_ENDPOINT={endpoint}\n", encoding="utf-8")

    live = config.resolve_parser_configs(kb_dir)
    with read_snapshot(kb_dir).activate():
        captured = config.resolve_parser_configs(kb_dir)

    assert live == captured
    active, providers = live
    assert active == "vlm_ocr"
    assert providers["local_libreoffice"].executable_path == "/kb/soffice"
    assert providers["local_libreoffice"].timeout_seconds == 23
    assert providers["vlm_ocr"].endpoint == endpoint
    assert providers["vlm_ocr"].enabled is False


@pytest.mark.integration
@pytest.mark.parametrize("provider_id", ["docling_local", "docling_serve", "mineru_api"])
@pytest.mark.parametrize("scope", ["global", "kb"])
def test_legacy_parser_selection_uses_builtin_parser(kb_dir, tmp_path, provider_id, scope):
    from ultrakb import config
    from ultrakb.config_snapshot import read_snapshot
    from ultrakb.converter import convert_document
    from ultrakb.locks import PrivateMaterialization

    legacy_settings = {
        "parser_provider": provider_id,
        "parser_providers": {provider_id: {"endpoint": "http://retired.test"}},
    }
    if scope == "kb":
        config_path = kb_dir / ".ultrakb/config.yaml"
        config.save_config(config_path, config.load_config(config_path) | legacy_settings)
    else:
        config_path = config.GLOBAL_CONFIG_PATH
        config.save_global_config(legacy_settings)
    original_config = config_path.read_bytes()
    active, configs = config.resolve_parser_configs(kb_dir)
    assert active == "builtin_light"
    assert provider_id not in configs

    pdf = _create_sample_pdf(tmp_path / "legacy.pdf")
    with read_snapshot(kb_dir).activate(), PrivateMaterialization() as workspace:
        active, configs = config.resolve_parser_configs(kb_dir)
        assert active == "builtin_light"
        assert provider_id not in configs
        converted = convert_document(
            pdf,
            kb_dir,
            staging_dir=workspace.directory,
            doc_name="legacy",
            private_workspace=workspace,
            validation_mode=ValidationMode.STRICT,
        )
        assert converted.source_path is not None
        assert "Second Page Section" in converted.source_path.read_text(encoding="utf-8")
    assert config_path.read_bytes() == original_config


@pytest.mark.integration
@pytest.mark.parametrize("scan_only,has_ocr_text", [(True, True), (False, True), (False, False)])
def test_enhanced_pdf_conversion_uses_frozen_parser_and_physical_pages(
    kb_dir, tmp_path, monkeypatch, scan_only, has_ocr_text
):
    from ultrakb.config import save_global_config
    from ultrakb.config_snapshot import read_snapshot
    from ultrakb.converter import convert_document
    from ultrakb.locks import PrivateMaterialization
    from ultrakb.source_pages import read_page_selection

    if scan_only:
        pdf = _create_scan_only_pdf(tmp_path / "source.pdf")
    else:
        pdf = tmp_path / "source.pdf"
        with pymupdf.open() as doc:
            doc.new_page()
            doc.new_page().insert_text((72, 110), "Body on the second physical page.")
            doc.save(pdf)
    physical_page = 1 if scan_only else 2
    captured_endpoint = "http://127.0.0.1:18081"
    saved_settings = {
        "parser_provider": "vlm_ocr",
        "parser_providers": {"vlm_ocr": {"endpoint": captured_endpoint}},
    }
    save_global_config(saved_settings)
    monkeypatch.setenv("ULTRAKB_VLM_OCR_CREDENTIAL_ENDPOINT", captured_endpoint)
    monkeypatch.setenv("ULTRAKB_VLM_OCR_API_KEY", "captured-test-key")
    snapshot = read_snapshot(kb_dir)
    monkeypatch.setenv("ULTRAKB_VLM_OCR_API_KEY", "later-test-key")
    saved_settings["parser_providers"]["vlm_ocr"]["endpoint"] = "http://127.0.0.1:18082"
    save_global_config(saved_settings)
    requests = []

    def respond(request):
        requests.append(request)
        if len(requests) < physical_page:
            return httpx.Response(503)
        content = "Recovered PDF text." if has_ocr_text else ""
        return httpx.Response(
            200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
        )

    def registry(*, configs, preferred_provider):
        parsers = ParserRegistry(preferred_provider=preferred_provider)
        config = configs["vlm_ocr"]
        parsers.register(
            VlmOcrParser(config=config, transport=httpx.MockTransport(respond)), config
        )
        parsers.register(BuiltinLightParser())
        return parsers

    monkeypatch.setattr("ultrakb.converter.create_default_parser_registry", registry)
    with snapshot.activate(), PrivateMaterialization() as workspace:
        stage = workspace.directory
        converted = convert_document(
            pdf, kb_dir, staging_dir=stage, doc_name="source", private_workspace=workspace
        )
        assert converted.source_path is not None
        pages = json.loads(converted.source_path.with_suffix(".json").read_text("utf-8"))

    assert len(requests) == physical_page
    for sent in requests:
        assert sent.url == httpx.URL(f"{captured_endpoint}/v1/chat/completions")
        assert sent.headers["Authorization"] == "Bearer captured-test-key"
    assert [page["page"] for page in pages] == list(range(1, physical_page + 1))
    expected = "Recovered PDF text." if has_ocr_text else "Body on the second physical page."
    assert expected in read_page_selection(pages, str(physical_page))["content"]
    if not scan_only:
        assert pages[0]["content"] == ""


@pytest.mark.integration
@pytest.mark.parametrize("permission", ["allowed", "deferred"])
def test_unavailable_or_deferred_ocr_retains_original_without_compiling(
    kb_dir, tmp_path, monkeypatch, permission
):
    from ultrakb.application.diagnostics import read_source_diagnostics
    from ultrakb.application.documents import import_document
    from ultrakb.application.execution import ExecutionContext
    from ultrakb.config import save_global_config
    from ultrakb.storage.catalog_store import CatalogStore
    from ultrakb.storage.database import open_database

    save_global_config(
        {
            "parser_provider": "vlm_ocr",
            "parser_providers": {
                "vlm_ocr": {
                    "enabled": permission == "deferred",
                    "endpoint": "http://explicit-parser.test",
                },
            },
        }
    )

    def unexpected_compile(*args, **kwargs):
        pytest.fail("An OCR gap reached the compiler")

    def unexpected_parser(*args, **kwargs):
        pytest.fail("An unavailable or deferred OCR provider received a document")

    monkeypatch.setattr(
        "ultrakb.application.storage_ingestion.compile_stored_unit", unexpected_compile
    )
    monkeypatch.setattr(VlmOcrParser, "transcribe", unexpected_parser)
    pdf = _create_scan_only_pdf(tmp_path / "scan.pdf")
    result = import_document(
        kb_dir, pdf, context=ExecutionContext(recognition_permission=permission)
    )
    assert result.status == "added" and result.units[0].status == "retained_only", result
    assert result.publication_id is None
    with open_database(kb_dir, read_only=True) as db:
        catalog = CatalogStore(kb_dir, db.identity)
        assert catalog.read_original(result.source_revision_id) == pdf.read_bytes()
        unit = catalog.unit_for_source(result.source_id, key="body")
        assert catalog.processing(unit.processing_id).content_state == "unreadable"
    if permission == "allowed":
        diagnostics = read_source_diagnostics(kb_dir, result.source_id)
        assert any(row["code"] == "pdf_scan_only_retained" for row in diagnostics["diagnostics"])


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
        requests.append(request)
        raise httpx.ReadTimeout("synthetic timeout", request=request)

    def unexpected(request):
        pytest.fail("The unselected remote provider received a document")

    class UnselectedRemoteParser(VlmOcrParser):
        capabilities = replace(VlmOcrParser.capabilities, provider_id="unselected_remote")

    registry = ParserRegistry()
    registry.register(BuiltinLightParser())
    for cls, handler in ((VlmOcrParser, unavailable), (UnselectedRemoteParser, unexpected)):
        config = ParserConfig(
            provider_id=cls.capabilities.provider_id, endpoint="http://127.0.0.1:18081"
        )
        registry.register(cls(config=config, transport=httpx.MockTransport(handler)), config)

    options = ParseOptions(preferred_provider="vlm_ocr", validation_mode=mode, max_pages=1)
    if mode is ValidationMode.STRICT:
        with pytest.raises(RuntimeError, match="synthetic timeout"):
            registry.parse(pdf, options=options)
    else:
        parsed = registry.parse(pdf, options=options)
        assert parsed.provider_id == "builtin_light"
        assert parsed.metadata["fallback_from"] == "vlm_ocr"
    assert len(requests) == 1


@pytest.mark.unit
def test_vlm_key_is_bound_to_the_configured_completion_endpoint(kb_dir):
    from ultrakb.config import resolve_parser_configs, update_parser_settings

    original = "http://127.0.0.1:18081/gateway"
    update_parser_settings("vlm_ocr", {"vlm_ocr": {"endpoint": original, "api_key": "test-key"}})
    update_parser_settings(providers={"vlm_ocr": {"endpoint": original + "/v1/"}}, kb_dir=kb_dir)
    config = resolve_parser_configs(kb_dir)[1]["vlm_ocr"]
    assert config.api_key == "test-key"
    assert VlmOcrParser(config=config).completion_endpoint == original + "/v1/chat/completions"

    update_parser_settings(
        providers={"vlm_ocr": {"endpoint": "http://127.0.0.1:18081/other"}}, kb_dir=kb_dir
    )
    assert resolve_parser_configs(kb_dir)[1]["vlm_ocr"].api_key is None
    update_parser_settings(providers={"vlm_ocr": {"endpoint": original + "/other"}})
    assert resolve_parser_configs()[1]["vlm_ocr"].api_key is None


def test_vlm_probe_uses_only_the_draft_endpoint_credentials(monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    from fastapi.testclient import TestClient

    from ultrakb.api import create_app
    from ultrakb.config import update_parser_settings

    observed = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            observed.append((self.path, self.headers.get("Authorization")))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"version": "fixture"}')

        def log_message(self, *_args):
            pass

    monkeypatch.setenv("ULTRAKB_API_TOKEN", "sidecar-fixture")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            target = f"http://127.0.0.1:{server.server_port}"
            update_parser_settings(
                "vlm_ocr", {"vlm_ocr": {"endpoint": target + "/configured", "api_key": "old-key"}}
            )
            headers = {"Authorization": "Bearer sidecar-fixture"}
            probes = (("/configured/v1/", None), ("/draft/v1", None), ("/draft/v1", "new-key"))
            with TestClient(create_app(), headers=headers) as client:
                for base, key in probes:
                    response = client.post(
                        "/api/v1/parsers/probe",
                        json={"provider_id": "vlm_ocr", "endpoint": target + base, "api_key": key},
                    )
                    assert response.status_code == 200, response.text
                    assert response.json()["available"], response.text
        finally:
            server.shutdown()
            thread.join(3)
    assert observed == [
        ("/configured/v1/models", "Bearer old-key"),
        ("/draft/v1/models", None),
        ("/draft/v1/models", "Bearer new-key"),
    ]


@pytest.mark.unit
def test_vlm_key_from_one_dotenv_layer_cannot_bind_to_another(kb_dir, monkeypatch):
    from ultrakb import config

    config.GLOBAL_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    (config.GLOBAL_CONFIG_DIR / ".env").write_text("ULTRAKB_VLM_OCR_API_KEY=global-fixture\n")
    endpoint = "http://127.0.0.1:18081/kb"
    (kb_dir / ".env").write_text(f"ULTRAKB_VLM_OCR_ENDPOINT={endpoint}\n")
    # CLI dotenv convenience may already have exported both individual values.
    monkeypatch.setenv("ULTRAKB_VLM_OCR_ENDPOINT", endpoint)
    monkeypatch.setenv("ULTRAKB_VLM_OCR_API_KEY", "global-fixture")
    candidate = config.resolve_parser_configs(kb_dir)[1]["vlm_ocr"]
    assert candidate.api_key is None
    assert (
        VlmOcrParser(config=candidate).probe().reason == "请重新保存与当前 VLM OCR 端点配对的密钥"
    )


@pytest.mark.unit
def test_vlm_ocr_parse_probe_and_fallback(tmp_path: Path):
    pdf = _create_sample_pdf(tmp_path / "paper.pdf")

    def vlm_ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == "Bearer test-vlm-key"
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen-vl-ocr"}], "version": "1.2.3"})
        if request.url.path == "/v1/chat/completions":
            body = json.loads(request.read().decode("utf-8"))
            assert body["model"] == "qwen-vl-ocr"
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": "OCR Transcribed Text"}, "finish_reason": "stop"}
                    ]
                },
            )
        return httpx.Response(404)

    vlm = VlmOcrParser(
        config=ParserConfig(
            provider_id="vlm_ocr",
            endpoint="http://127.0.0.1:18083",
            api_key="test-vlm-key",
            model="qwen-vl-ocr",
        ),
        transport=httpx.MockTransport(vlm_ok_handler),
    )
    status = vlm.probe()
    assert status.available is True
    assert status.health is ProviderHealth.AVAILABLE
    assert status.version == "1.2.3"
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
            provider_id="failing_parser",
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

    registry = ParserRegistry(preferred_provider="failing_parser")
    registry.register(BuiltinLightParser())
    registry.register(ExplodingParser())

    doc = registry.parse(pdf, options=ParseOptions())
    assert doc.provider_id == "builtin_light"
    assert "Main Architecture Title" in doc.markdown
    assert any(
        d.code == "parser_fallback_builtin_light" and d.severity is ValidationSeverity.AUTO_REPAIRED
        for d in doc.diagnostics
    )

    default_reg = create_default_parser_registry()
    statuses = default_reg.probe_all(active_network_probe=False)
    assert any(s.provider_id == "builtin_light" and s.available for s in statuses)
