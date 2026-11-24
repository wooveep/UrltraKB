"""Tests for Track 1: ParserRegistry main-chain wiring, E8/E9 resilience, and policy switches."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import urllib.error
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pymupdf
import pytest

from ultrakb import frontmatter
from ultrakb.agent._fences import strip_code_fences
from ultrakb.agent.compile_delivery import publish_compile_results
from ultrakb.agent.compile_plan import CompilePlan, PlanGroup, parse_compile_plan
from ultrakb.agent.link_registry import FrozenLinkRegistry, LinkTarget
from ultrakb.agent.page_figures import PageFigures, validate_ranges
from ultrakb.agent.page_response import PageResponseError, parse_page
from ultrakb.agent.partition_planning import _coverage
from ultrakb.application.documents import import_document
from ultrakb.application.settings import apply_kb_config_patch
from ultrakb.application.settings_data import KbConfigPatchRequest
from ultrakb.application.views import storage_scope
from ultrakb.compilation_report import (
    CompilationIncomplete,
    CompileReport,
    collect_compile_report,
    compilation_attempt,
)
from ultrakb.config import update_parser_settings, update_validation_mode
from ultrakb.converter import convert_document
from ultrakb.figure_assets import FigureOccurrence
from ultrakb.import_text import (
    ImportTextRejected,
    preflight_import_text,
    validate_text_preflight,
)
from ultrakb.inputs import InputChanged, copy_stable, prepared_input
from ultrakb.locks import PrivateMaterialization, kb_ingest_lock
from ultrakb.mutation import (
    DocumentRollbackIsolatedError,
    MutationSnapshot,
    RecoveryRequired,
    isolated_journals_dir,
    mutation_scope,
    repair_marker,
)
from ultrakb.office.convert import _check_pdf_header
from ultrakb.parsing import (
    BuiltinLightParser,
    DoclingServeParser,
    LayoutMode,
    MinerUApiParser,
    ParseOptions,
    ParserConfig,
    ParserRegistry,
)
from ultrakb.processing_policy import classify_markdown_tokens
from ultrakb.recognition.models import RecognitionGap
from ultrakb.recognition.policy import determine_gate
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.compile_outcomes import CompileOutcome
from ultrakb.storage.database import create_database, open_database
from ultrakb.storage.diagnostics_store import DiagnosticsStore
from ultrakb.storage.execution_store import ExecutionStore
from ultrakb.storage.import_candidates import ImportCandidates
from ultrakb.storage.knowledge_store import KnowledgeStore
from ultrakb.storage.pending_store import PendingStore
from ultrakb.text_encoding import decode_text, inspect_text_encoding
from ultrakb.url_ingest import fetch_url_to_raw
from ultrakb.validation_policy import ValidationMode, ValidationPolicy, ValidationSeverity

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAADUlEQVR4nGP4z8BAEmIY1TdqEQYAAABJRU5ErkJggg=="
)


def _make_sample_pdf(path: Path, text: str = "Sample PDF body text") -> Path:
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 72), text, fontsize=12)
        doc.save(str(path))
    return path


def _make_scan_pdf(path: Path) -> Path:
    with pymupdf.open() as doc:
        page = doc.new_page()
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 80), 0)
        pix.set_rect(pix.irect, (40, 40, 40))
        page.insert_image(pymupdf.Rect(72, 72, 240, 240), pixmap=pix)
        doc.save(str(path))
    return path


def _make_minimal_docx(path: Path, text: str = "DOCX resilience body") -> Path:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.'
        'wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body>"
        "</w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document_xml)
        zf.writestr("word/media/image1.png", _TINY_PNG)
    return path


def _fake_http_response(*, body: bytes, headers: dict[str, str], final_url: str = ""):
    class _Headers:
        def __init__(self, raw: dict[str, str]) -> None:
            self._raw = {k.lower(): v for k, v in raw.items()}

        def get(self, key: str, default=None):
            return self._raw.get(key.lower(), default)

    resp = MagicMock()
    resp.headers = _Headers(headers)
    stream = io.BytesIO(body)
    resp.read = stream.read
    resp.geturl = lambda: final_url
    resp.__enter__ = lambda self: resp
    resp.__exit__ = lambda *args: None
    return resp


# ---------------------------------------------------------------------------
# 1. ParserRegistry chaining & main-chain integration
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_parser_registry_chains_secondary_provider_without_truncation(tmp_path: Path):
    pdf = _make_sample_pdf(tmp_path / "chain.pdf")
    mineru_cfg = ParserConfig(provider_id="mineru_api", endpoint="http://127.0.0.1:19001")
    docling_cfg = ParserConfig(provider_id="docling_serve", endpoint="http://127.0.0.1:19002")

    failing_mineru = MinerUApiParser(
        config=mineru_cfg,
        transport=httpx.MockTransport(lambda _req: httpx.Response(503, text="down")),
    )
    working_docling = DoclingServeParser(
        config=docling_cfg,
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(200, json={"document": {"md_content": "# From Docling"}})
        ),
    )

    registry = ParserRegistry(preferred_provider="mineru_api")
    registry.register(BuiltinLightParser())
    registry.register(failing_mineru, mineru_cfg)
    registry.register(working_docling, docling_cfg)

    doc = registry.parse(pdf, options=ParseOptions(preferred_provider="mineru_api"))
    assert doc.provider_id == "docling_serve"
    assert "From Docling" in doc.markdown
    assert any(
        d.code == "parser_fallback_builtin_light" and d.severity is ValidationSeverity.AUTO_REPAIRED
        for d in doc.diagnostics
    )


@pytest.mark.unit
def test_converter_office_lenient_falls_back_to_builtin_light_and_strict_raises(
    kb_dir: Path, tmp_path: Path
):
    docx = _make_minimal_docx(tmp_path / "report.docx", "Quarterly architecture memo")
    apply_kb_config_patch(
        kb_dir,
        KbConfigPatchRequest(
            kb=str(kb_dir),
            config={"office_runtime_path": str(tmp_path / "missing-office")},
        ),
    )
    with PrivateMaterialization() as private:
        with collect_compile_report(policy=ValidationMode.LENIENT) as report:
            res = convert_document(
                docx,
                kb_dir,
                staging_dir=private.directory,
                doc_name="report-doc",
                private_workspace=private,
            )
        assert res.parser_provider == "builtin_light"
        assert res.source_path is not None and res.source_path.is_file()
        assert "Quarterly architecture memo" in res.source_path.read_text(encoding="utf-8")
        assert any(
            d.code == "parser_fallback_builtin_light"
            and d.severity is ValidationSeverity.AUTO_REPAIRED
            for d in res.diagnostics
        )
        assert any(d.code == "parser_fallback_builtin_light" for d in report.diagnostics)
        assert (private.directory / "wiki/sources/report-doc.json").is_file()

    # Strict mode preserves original failure
    update_validation_mode(ValidationMode.STRICT, kb_dir=kb_dir)
    with PrivateMaterialization() as private_strict, pytest.raises(Exception):
        convert_document(
            docx,
            kb_dir,
            staging_dir=private_strict.directory,
            doc_name="report-strict",
            private_workspace=private_strict,
        )


@pytest.mark.unit
def test_converter_external_provider_fallback_and_non_pdf17_check(kb_dir: Path, tmp_path: Path):
    pdf = _make_sample_pdf(tmp_path / "paper.pdf", "Fallback paper content")
    update_parser_settings(
        "mineru_api",
        {"mineru_api": {"endpoint": ""}},
        kb_dir=kb_dir,
    )
    with PrivateMaterialization() as private:
        res = convert_document(
            pdf,
            kb_dir,
            staging_dir=private.directory,
            doc_name="paper-doc",
            private_workspace=private,
        )
        assert res.parser_provider == "builtin_light"
        assert res.source_path is not None
        assert "Fallback paper content" in res.source_path.read_text(encoding="utf-8")
        assert any(d.code == "parser_fallback_builtin_light" for d in res.diagnostics)

    # Office PDF header check: non-1.7 PDF accepted in lenient, rejected in strict
    notes: list[str] = []
    with collect_compile_report(policy=ValidationMode.LENIENT) as report:
        _check_pdf_header(
            b"%PDF-1.4\nbody",
            strict=False,
            source=pdf,
            diagnostics=notes,
            label="Office",
        )
    assert notes and "PDF 1.7" in notes[0]
    assert any(d.code == "office_non_pdf17_accepted" for d in report.diagnostics)
    with pytest.raises(ValueError, match="PDF 1.7"):
        _check_pdf_header(
            b"%PDF-1.4\nbody",
            strict=True,
            source=pdf,
            diagnostics=[],
            label="Office",
        )


# ---------------------------------------------------------------------------
# 2. E8 / E9 Resilience items
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_text_encoding_lenient_fallback_and_strict_rejection():
    # High-chaos mixed bytes with no valid lossless charset_normalizer match or GB18030 decode
    lossy_bytes = b"header " + bytes(range(0x80, 0xFF)) + b"\xfe\xff\x81\x8d\x8f tail"
    with collect_compile_report(policy=ValidationMode.LENIENT) as report:
        decoded, decision, diags = decode_text(lossy_bytes, policy=ValidationMode.LENIENT)
        frozen = inspect_text_encoding(lossy_bytes, policy=ValidationMode.LENIENT)
        redecoded, _, _ = decode_text(lossy_bytes, frozen, policy=ValidationMode.LENIENT)

    assert "header" in decoded and "tail" in decoded
    assert redecoded == decoded
    assert decision.basis == "detected"
    assert diags
    assert any(
        d.code == "text_encoding_lossy_fallback" and d.severity is ValidationSeverity.SOFT_WARNING
        for d in report.diagnostics
    )

    with pytest.raises(ValueError):
        decode_text(lossy_bytes, policy=ValidationMode.STRICT)


@pytest.mark.unit
def test_import_text_cjk_repetition_soft_warning_in_lenient_vs_strict(kb_dir: Path, tmp_path: Path):
    repeated = tmp_path / "repeated.md"
    repeated.write_text(
        "参" * 32 + "资料\n" + "参" * 40 + "标准\n" + "参" * 35 + "测试",
        encoding="utf-8",
    )
    with prepared_input(repeated) as ready:
        assessment = preflight_import_text(kb_dir, ready)
        assert assessment.findings
        with collect_compile_report(policy=ValidationMode.LENIENT) as report:
            validate_text_preflight(ready, assessment, policy=ValidationMode.LENIENT)
        assert any(
            d.code == "import_text_repeated_cjk_warning"
            and d.severity is ValidationSeverity.SOFT_WARNING
            for d in report.diagnostics
        )

        with pytest.raises(ImportTextRejected):
            validate_text_preflight(ready, assessment, policy=ValidationMode.STRICT)


@pytest.mark.unit
def test_url_ingest_arbitrary_extensions_length_mismatch_bs4_and_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("ultrakb.url_ingest._RETRY_BASE_DELAY", 0.0)

    # 1. Arbitrary SUPPORTED_EXTENSIONS & text/plain
    md_resp = _fake_http_response(
        body=b"# Remote Markdown\n\nBody text.",
        headers={"Content-Type": "text/markdown"},
        final_url="https://example.com/docs/guide.md",
    )
    with patch("urllib.request.urlopen", return_value=md_resp):
        saved_md = fetch_url_to_raw("https://example.com/docs/guide.md", tmp_path)
    assert saved_md is not None and saved_md.suffix == ".md"
    assert "Remote Markdown" in saved_md.read_text(encoding="utf-8")

    txt_resp = _fake_http_response(
        body=b"plain notes line 1",
        headers={"Content-Type": "text/plain; charset=utf-8"},
        final_url="https://example.com/notes",
    )
    with patch("urllib.request.urlopen", return_value=txt_resp):
        saved_txt = fetch_url_to_raw("https://example.com/notes", tmp_path)
    assert saved_txt is not None and saved_txt.suffix == ".txt"

    # 2. Content-Length mismatch: soft_warning in lenient, OSError in strict
    short_pdf = b"%PDF-1.4\nshort"
    mismatch_resp = _fake_http_response(
        body=short_pdf,
        headers={"Content-Type": "application/pdf", "Content-Length": "9999"},
        final_url="https://example.com/mismatch.pdf",
    )
    qualities: list[str] = []
    with (
        collect_compile_report(policy=ValidationMode.LENIENT) as report,
        patch("urllib.request.urlopen", return_value=mismatch_resp),
    ):
        kept = fetch_url_to_raw(
            "https://example.com/mismatch.pdf",
            tmp_path,
            on_quality=qualities.append,
            validation_mode=ValidationMode.LENIENT,
        )
    assert kept is not None and kept.is_file() and kept.read_bytes() == short_pdf
    assert "content_length_mismatch" in qualities
    assert any(
        d.code == "url_content_length_mismatch" and d.severity is ValidationSeverity.SOFT_WARNING
        for d in report.diagnostics
    )

    strict_resp = _fake_http_response(
        body=short_pdf,
        headers={"Content-Type": "application/pdf", "Content-Length": "9999"},
        final_url="https://example.com/strict-mismatch.pdf",
    )
    with (
        patch("urllib.request.urlopen", return_value=strict_resp),
        pytest.raises(OSError, match="declared length"),
    ):
        fetch_url_to_raw(
            "https://example.com/strict-mismatch.pdf",
            tmp_path,
            validation_mode=ValidationMode.STRICT,
        )

    # 3. BeautifulSoup fallback when trafilatura.extract returns None
    html_resp = _fake_http_response(
        body=(
            b"<!doctype html><html><head><title>Fallback Page</title></head>"
            b"<body><p>Hello</p></body></html>"
        ),
        headers={"Content-Type": "text/html"},
    )
    bs4_html = (
        "<html><head><title>BS4 Title</title></head>"
        "<body><script>bad()</script><main><h1>Heading</h1>"
        "<p>Useful fallback content.</p></main></body></html>"
    )
    with (
        collect_compile_report(policy=ValidationMode.LENIENT) as bs4_report,
        patch("urllib.request.urlopen", return_value=html_resp),
        patch("trafilatura.fetch_url", return_value=bs4_html),
        patch("trafilatura.extract", return_value=None),
        patch("trafilatura.extract_metadata", return_value=None),
    ):
        bs4_path = fetch_url_to_raw("https://example.com/fallback-html", tmp_path)
    assert bs4_path is not None and bs4_path.is_file()
    content = bs4_path.read_text(encoding="utf-8")
    assert "Useful fallback content." in content and "bad()" not in content
    assert any(d.code == "url_html_bs4_fallback" for d in bs4_report.diagnostics)

    # 4. 3x exponential backoff retry on transient network/timeout errors
    attempts = {"count": 0}
    sleeps: list[float] = []
    monkeypatch.setattr("ultrakb.url_ingest._RETRY_BASE_DELAY", 0.25)
    monkeypatch.setattr("ultrakb.url_ingest.time.sleep", sleeps.append)

    def flaky_urlopen(req, timeout=30):
        attempts["count"] += 1
        if attempts["count"] <= 2:
            raise urllib.error.URLError("temporary network blip")
        return _fake_http_response(
            body=b"recovered after retry",
            headers={"Content-Type": "text/plain"},
            final_url="https://example.com/retry.txt",
        )

    with patch("urllib.request.urlopen", side_effect=flaky_urlopen):
        retried = fetch_url_to_raw("https://example.com/retry.txt", tmp_path)
    assert retried is not None and retried.read_text(encoding="utf-8") == "recovered after retry"
    assert attempts["count"] == 3
    assert sleeps == [0.25, 0.5]


@pytest.mark.unit
def test_copy_stable_retries_on_stat_change_up_to_three_times(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    src = tmp_path / "live.txt"
    dst = tmp_path / "frozen.txt"
    src.write_text("stable payload", encoding="utf-8")

    real_stat = Path.stat
    calls = {"n": 0}

    def flaky_stat(self: Path, *args, **kwargs):
        st = real_stat(self, *args, **kwargs)
        if self == src:
            calls["n"] += 1
            # First two attempts see mtime_ns jump on the post-copy stat (calls 2 and 4)
            if calls["n"] in {2, 4}:
                return SimpleNamespace(
                    st_dev=st.st_dev,
                    st_ino=st.st_ino,
                    st_size=st.st_size,
                    st_mtime_ns=st.st_mtime_ns + 999,
                )
        return st

    monkeypatch.setattr(Path, "stat", flaky_stat)
    with collect_compile_report(policy=ValidationMode.LENIENT) as report:
        digest = copy_stable(src, dst, max_retries=3, retry_delay=0.0)
    assert digest and dst.read_text(encoding="utf-8") == "stable payload"
    assert any(d.code == "input_changed_retry_succeeded" for d in report.diagnostics)

    # Always changing fails after exhausting retries
    def always_changing_stat(self: Path, *args, **kwargs):
        st = real_stat(self, *args, **kwargs)
        if self == src:
            calls["n"] += 1
            return SimpleNamespace(
                st_dev=st.st_dev,
                st_ino=st.st_ino + calls["n"],
                st_size=st.st_size,
                st_mtime_ns=st.st_mtime_ns + calls["n"],
            )
        return st

    monkeypatch.setattr(Path, "stat", always_changing_stat)
    with pytest.raises(InputChanged):
        copy_stable(src, tmp_path / "frozen2.txt", max_retries=3, retry_delay=0.0)


@pytest.mark.integration
def test_recognition_scan_only_retained_only_in_lenient_vs_blocked_in_strict(
    kb_dir: Path, tmp_path: Path
):
    gap = RecognitionGap(
        page=1, kind="body", status="not_attempted", required=True, reason="ocr_off"
    )
    assert (
        determine_gate("scan_only", (), (gap,), validation_mode=ValidationMode.LENIENT)
        == LayoutMode.RETAINED_ONLY.value
    )
    assert (
        determine_gate("unresolved", (), (gap,), validation_mode=ValidationMode.LENIENT)
        == LayoutMode.RETAINED_ONLY.value
    )
    assert (
        determine_gate("scan_only", (), (gap,), validation_mode=ValidationMode.STRICT)
        == "paused_required_body_gap"
    )

    scan_pdf = _make_scan_pdf(tmp_path / "scan-lenient.pdf")
    with open_database(kb_dir, read_only=True) as db:
        identity = db.identity
    lenient_res = import_document(kb_dir, scan_pdf, scope=storage_scope(kb_dir, identity))
    assert lenient_res.status == "added"
    assert lenient_res.units[0].status == LayoutMode.RETAINED_ONLY.value
    assert LayoutMode.RETAINED_ONLY.value in lenient_res.quality
    diags = DiagnosticsStore(kb_dir, identity).list_diagnostics(source_id=lenient_res.source_id)
    assert any(
        d.item.code == "pdf_scan_only_retained"
        and d.item.severity is ValidationSeverity.SOFT_WARNING
        and d.item.recoverable is True
        and d.item.suggested_action == "configure_parser"
        for d in diags
    )

    # Strict mode blocks with paused_required_body_gap
    update_validation_mode(ValidationMode.STRICT, kb_dir=kb_dir)
    scan_pdf_strict = _make_scan_pdf(tmp_path / "scan-strict.pdf")
    strict_res = import_document(kb_dir, scan_pdf_strict, scope=storage_scope(kb_dir, identity))
    assert strict_res.status == "blocked"
    assert strict_res.units[0].status == "paused_required_body_gap"


@pytest.mark.unit
def test_frontmatter_flow_style_rebuilt_in_lenient_rejected_in_strict():
    flow_doc = '---\n{type: "Concept", title: "Cache", tags: [a, b]}\n---\n\nBody text.\n'
    with collect_compile_report(policy=ValidationMode.LENIENT) as report:
        merged = frontmatter.merge_aliases(flow_doc, ["LRU Cache"], policy=ValidationMode.LENIENT)
    parsed = frontmatter.parse(merged)
    assert parsed["type"] == "Concept"
    assert parsed["title"] == "Cache"
    assert parsed["tags"] == ["a", "b"]
    assert parsed["aliases"] == ["LRU Cache"]
    assert "Body text." in merged
    assert any(
        d.code == "frontmatter_rebuilt" and d.severity is ValidationSeverity.AUTO_REPAIRED
        for d in report.diagnostics
    )

    with pytest.raises(ValueError, match="flow-style"):
        frontmatter.merge_aliases(flow_doc, ["LRU Cache"], policy=ValidationMode.STRICT)

    with collect_compile_report(policy=ValidationMode.LENIENT) as norm_report:
        normalized = frontmatter.normalize_frontmatter(flow_doc, policy=ValidationMode.LENIENT)
    assert frontmatter.parse(normalized)["title"] == "Cache"
    assert any(d.code == "frontmatter_rebuilt" for d in norm_report.diagnostics)


@pytest.mark.unit
def test_mutation_single_doc_rollback_failure_isolates_without_locking_kb(
    kb_dir: Path, monkeypatch: pytest.MonkeyPatch
):
    doc_a = kb_dir / "wiki/summaries/doc-a.md"
    doc_b = kb_dir / "wiki/summaries/doc-b.md"
    doc_a.parent.mkdir(parents=True, exist_ok=True)
    doc_a.write_text("original A", encoding="utf-8")

    real_rollback = MutationSnapshot.rollback

    def fail_once_for_doc_a(self: MutationSnapshot) -> None:
        if any(p.name == "doc-a.md" for p in self.entries):
            raise OSError("disk hiccup during doc-a rollback")
        real_rollback(self)

    monkeypatch.setattr(MutationSnapshot, "rollback", fail_once_for_doc_a)

    with (
        kb_ingest_lock(kb_dir / ".ultrakb"),
        collect_compile_report(policy=ValidationMode.LENIENT) as report,
        pytest.raises(DocumentRollbackIsolatedError),
    ):
        with mutation_scope(kb_dir, [doc_a], operation="import-document"):
            doc_a.write_text("corrupted A", encoding="utf-8")
            raise RuntimeError("import failed mid-flight")

    # Whole KB is NOT locked: no needs-repair.json, isolated journal saved
    assert not repair_marker(kb_dir).exists()
    assert list(isolated_journals_dir(kb_dir).glob("*.json"))
    assert any(d.code == "document_rollback_isolated" for d in report.diagnostics)

    # Subsequent mutations on other documents still succeed cleanly
    with kb_ingest_lock(kb_dir / ".ultrakb"):
        with mutation_scope(kb_dir, [doc_b], operation="import-document"):
            doc_b.write_text("clean B", encoding="utf-8")
    assert doc_b.read_text(encoding="utf-8") == "clean B"

    # Whole-KB metadata rollback failure STILL writes needs-repair.json
    cfg = kb_dir / ".ultrakb/config.yaml"
    cfg.write_text("model: test\n", encoding="utf-8")
    monkeypatch.setattr(
        MutationSnapshot,
        "rollback",
        lambda self: (_ for _ in ()).throw(OSError("metadata rollback failed")),
    )
    with kb_ingest_lock(kb_dir / ".ultrakb"), pytest.raises(RecoveryRequired):
        with mutation_scope(kb_dir, [cfg], operation="update-config"):
            cfg.write_text("broken\n", encoding="utf-8")
            raise RuntimeError("config write failed")
    assert repair_marker(kb_dir).exists()


@pytest.mark.integration
def test_import_candidates_rebase_and_partial_conflict_split(tmp_path: Path):
    root = tmp_path / "kb"
    identity = create_database(root)
    store = KnowledgeStore(root, identity)
    pub0 = store.publish(
        store.prepare_revision(
            {
                "index.md": b"# Index\n- [Init](summaries/init.md)\n",
                "summaries/init.md": b"# Init\n",
                "concepts/shared.md": b"# Shared\n\nOriginal generated.\n",
            },
            expected=None,
            generated_paths=("summaries/init.md", "concepts/shared.md"),
        )
    )
    base0 = store.bind(pub0.publication_id)

    # Admit a source + unit + pending work + active execution
    catalog = CatalogStore(root, identity)
    src = tmp_path / "docb.md"
    src.write_text("# Doc B\n\nFacts.", encoding="utf-8")
    rev = catalog.admit(src, source_key="docb")
    proc = catalog.retain_processing(
        rev.revision_id,
        {"docb.md": src},
        body_path="docb.md",
        fingerprint="fp-docb",
        operation_id="op-docb",
        decision=classify_markdown_tokens(20),
    )
    unit = catalog.plan_unit(proc.processing_id, key="body", doc_name="docb")
    exec_store = ExecutionStore(root, identity)
    execution = exec_store.begin("compile", fingerprint="fp-test-rebase", max_calls=10)
    pending = PendingStore(root, identity)
    work = pending.enqueue(rev.revision_id, unit_revision_id=unit.unit_revision_id)
    work = pending.start(pending.claim(intent_id=work.intent_id))
    pending.bind_execution(work, execution)

    # 1. Concurrent head advances on unrelated page -> rebase succeeds cleanly
    pub1 = store.publish(
        store.prepare_changes(
            base0,
            {
                "index.md": b"# Index\n- [Init](summaries/init.md)\n- [DocA](summaries/doca.md)\n",
                "summaries/doca.md": b"# Doc A\n",
            },
            generated_paths=("summaries/doca.md",),
        )
    )
    assert pub1.publication_id != pub0.publication_id

    prepared_b = store._prepare_revision(
        {
            "index.md": b"# Index\n- [Init](summaries/init.md)\n- [DocB](summaries/docb.md)\n",
            "summaries/docb.md": b"# Doc B\n\nCompiled summary.\n",
        },
        expected=base0.publication_id,
        view_id="legacy",
        base=base0,
        import_work=work,
        unit_revisions=(unit.unit_revision_id,),
        index_revisions=(),
        page_inputs={"summaries/docb.md": (unit.unit_revision_id,)},
        generated_paths=("summaries/docb.md",),
        compile_outcome=CompileOutcome(),
    )
    candidates = ImportCandidates(root, identity)
    cand = candidates.retain(prepared_b, base0, execution)
    assert "knowledge_baseline_changed" in cand["conflicts"]

    rebased = candidates.rebase_or_split(cand, execution, allow_partial_publish=True)
    assert rebased["action"] == "rebased"
    assert rebased["conflicts"] == ()
    pub_rebased = store.publish(
        rebased["candidate"]["prepared"], execution_id=execution.execution_id
    )
    latest = store.bind(pub_rebased.publication_id)
    assert b"Doc A" in latest.read("summaries/doca.md")
    assert b"Compiled summary." in latest.read("summaries/docb.md")
    assert b"DocA" in latest.read("index.md") and b"DocB" in latest.read("index.md")

    # 2. Partial conflict: human edits concepts/shared.md while docC compiles clean + conflicted
    src_c = tmp_path / "docc.md"
    src_c.write_text("# Doc C\n\nNew facts.", encoding="utf-8")
    rev_c = catalog.admit(src_c, source_key="docc")
    proc_c = catalog.retain_processing(
        rev_c.revision_id,
        {"docc.md": src_c},
        body_path="docc.md",
        fingerprint="fp-docc",
        operation_id="op-docc",
        decision=classify_markdown_tokens(20),
    )
    unit_c = catalog.plan_unit(proc_c.processing_id, key="body", doc_name="docc")
    work_c = pending.enqueue(rev_c.revision_id, unit_revision_id=unit_c.unit_revision_id)
    work_c = pending.start(pending.claim(intent_id=work_c.intent_id))
    pending.bind_execution(work_c, execution)

    # Human manually edits concepts/shared.md (making head advance + human-protected)
    store.publish(
        store.prepare_changes(
            latest,
            {"concepts/shared.md": b"# Shared\n\nHuman edited note.\n"},
        )
    )
    prepared_c = store._prepare_revision(
        {
            "summaries/docc.md": b"# Doc C\n\nClean summary.\n",
            "concepts/shared.md": b"# Shared\n\nCompiler overwrite attempt.\n",
        },
        expected=latest.publication_id,
        view_id="legacy",
        base=latest,
        import_work=work_c,
        unit_revisions=(*latest.unit_revisions(), unit_c.unit_revision_id),
        index_revisions=(),
        page_inputs={
            **latest.page_input_revisions(),
            "summaries/docc.md": (unit_c.unit_revision_id,),
            "concepts/shared.md": (unit_c.unit_revision_id,),
        },
        generated_paths=("summaries/docc.md", "concepts/shared.md"),
        compile_outcome=CompileOutcome(),
    )
    cand_c = candidates.retain(prepared_c, latest, execution)
    split = candidates.rebase_or_split(cand_c, execution, allow_partial_publish=True)
    assert split["action"] == "split"
    assert split["published_pages"] == ("summaries/docc.md",)
    assert split["conflicts"] == ("concepts/shared.md",)
    head_after_split = store.bind()
    assert b"Clean summary." in head_after_split.read("summaries/docc.md")
    assert b"Human edited note." in head_after_split.read("concepts/shared.md")
    assert split["candidate"]["conflicts"] == ("concepts/shared.md",)


@pytest.mark.unit
def test_partition_planning_and_page_figures_lenient_degradation(tmp_path: Path):
    work = [{"node_id": "n1"}, {"node_id": "n2"}]
    partial_value = {
        "coverage": [{"id": "n1", "candidates": [], "reason": "Covered."}],
        "candidates": [],
    }
    with collect_compile_report(policy=ValidationMode.LENIENT) as report:
        res = _coverage(
            partial_value,
            work,
            types=["product", "other"],
            sanitize=lambda s: s.lower(),
            known_node_ids={"n1", "n2"},
            policy=ValidationMode.LENIENT,
        )
    assert {r["id"] for r in res["coverage"]} == {"n1", "n2"}
    assert any(
        d.code == "partition_coverage_missing_placeholder"
        and d.severity is ValidationSeverity.SOFT_WARNING
        for d in report.diagnostics
    )
    with pytest.raises(ValueError, match="Missing coverage conclusion"):
        _coverage(
            partial_value,
            work,
            types=["product", "other"],
            sanitize=lambda s: s.lower(),
            known_node_ids={"n1", "n2"},
            policy=ValidationMode.STRICT,
        )

    # PageFigures: unregistered inline image degraded safely in lenient, rejected in strict
    wiki = tmp_path / "wiki"
    (wiki / "concepts").mkdir(parents=True)
    img_path = wiki / "sources/images/valid.png"
    img_path.parent.mkdir(parents=True)
    img_path.write_bytes(_TINY_PNG)
    fig_id = "1" * 64
    fig = FigureOccurrence(
        occurrence_id=fig_id,
        source_path="sources/doc.md",
        source_digest="a" * 64,
        location={"page": 1},
        ordinal=0,
        original_path="sources/images/valid.png",
        asset_path="sources/images/valid.png",
        asset_digest=hashlib.sha256(_TINY_PNG).hexdigest(),
        caption="Valid diagram",
    )
    pf = PageFigures(
        wiki=wiki,
        ranges=({"id": "r1", "figures": [fig_id]},),
        figures=(fig,),
    )
    page_val = {
        "source_ranges": ["invalid-id"],
        "content": "# Concept\n\nSee ![ghost](images/invented.png) for details.",
    }
    with collect_compile_report(policy=ValidationMode.LENIENT) as fig_report:
        assert validate_ranges(page_val, ("r1",), policy=ValidationMode.LENIENT) == ["r1"]
        decorated = pf.decorate("concepts/demo.md", page_val, policy=ValidationMode.LENIENT)
    assert "[未登记图片: images/invented.png]" in decorated["content"]
    assert any(
        d.code == "figure_unregistered_reference_degraded"
        and d.severity is ValidationSeverity.SOFT_WARNING
        for d in fig_report.diagnostics
    )
    with pytest.raises(PageResponseError, match="figure_invalid_reference"):
        pf.decorate(
            "concepts/demo.md",
            {
                "source_ranges": ["r1"],
                "content": "# Concept\n\n![ghost](images/invented.png)",
            },
            policy=ValidationMode.STRICT,
        )


# ---------------------------------------------------------------------------
# 3. Policy switches & shared code-fence stripping
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_policy_switches_wired_to_report_delivery_and_link_registry(kb_dir: Path):
    # allow_partial_publish=False in LENIENT mode blocks on deferred pages
    policy_no_partial = ValidationPolicy(
        mode=ValidationMode.LENIENT,
        allow_partial_publish=False,
        enable_llm_link_disambiguation=True,
    )
    rep = CompileReport(policy=ValidationMode.LENIENT, allow_partial_publish=False)
    rep.deferred_pages.append("concepts/failed.md")
    with pytest.raises(CompilationIncomplete):
        rep.require_complete()

    # allow_partial_publish=True in STRICT mode allows partial publish
    rep_strict_partial = CompileReport(policy=ValidationMode.STRICT, allow_partial_publish=True)
    rep_strict_partial.deferred_pages.append("concepts/failed.md")
    rep_strict_partial.require_complete()

    plan = CompilePlan(
        concepts=PlanGroup(
            create=[
                {"name": "ok-one", "title": "Ok One"},
                {"name": "bad-one", "title": "Bad One"},
            ]
        ),
        entities=PlanGroup(),
    )
    with pytest.raises(CompilationIncomplete):
        with compilation_attempt(policy=policy_no_partial):
            publish_compile_results(
                kb_dir / "wiki",
                "manual-switch",
                plan,
                summary="Summary",
                rewrite_summary=True,
                concept_results=[
                    ("ok-one", "# Ok One\n\nBody.", False, "Brief"),
                    RuntimeError("single failure"),
                ],
            )

    # enable_llm_link_disambiguation override via active ValidationPolicy
    reg = FrozenLinkRegistry(
        [
            LinkTarget("concepts/cache", names=("Cache",)),
            LinkTarget("entities/cache", names=("Cache",)),
        ]
    )
    with collect_compile_report(policy=policy_no_partial):
        with pytest.raises(PageResponseError) as exc:
            reg.render("See [[Cache]] and [[Unknown]].")
        assert exc.value.code in {"page_link_ambiguous", "page_link_unresolved"}

    # Strict mode with enable_llm_link_disambiguation=False strips instead of raising
    strict_no_disambig = ValidationPolicy(
        mode=ValidationMode.STRICT,
        allow_partial_publish=False,
        enable_llm_link_disambiguation=False,
    )
    with collect_compile_report(policy=strict_no_disambig):
        rendered = reg.render("See [[Cache]] and [[Unknown]].")
    assert rendered == "See Cache and Unknown."


@pytest.mark.unit
def test_shared_strip_code_fences_in_plan_and_page_response():
    cleaned, stripped = strip_code_fences('Preamble\n```json\n{"a": 1}\n```\nTrailing')
    assert stripped is True and cleaned == '{"a": 1}'

    fenced_plan = (
        'Here is the plan:\n```json\n{"concepts": {"create": [{"name": "x", "title": "X"}]}}\n```'
    )
    plan = parse_compile_plan(
        fenced_plan,
        json.loads,
        existing={"concepts": set(), "entities": set()},
        entity_types=frozenset({"other"}),
        sanitize=str.lower,
        policy=ValidationMode.LENIENT,
    )
    assert [c["name"] for c in plan.concepts.create] == ["x"]

    fenced_page = '```json\n{"description": "D", "content": "Body"}\n```'
    page = parse_page(fenced_page, policy=ValidationMode.LENIENT)
    assert page["content"] == "Body"
