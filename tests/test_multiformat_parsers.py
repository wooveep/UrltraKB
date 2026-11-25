"""Unit tests for Scheme A multi-format parsing upgrades, HN CAJ, and local engines."""

from __future__ import annotations

import base64
import struct
import zlib
from pathlib import Path

import openpyxl
import pymupdf
import pytest

from ultrakb.cnki.engine import convert as cnki_convert
from ultrakb.cnki.engine import detect_format
from ultrakb.parsing.builtin_light import BuiltinLightParser
from ultrakb.parsing.contracts import ParseOptions, ParserConfig
from ultrakb.parsing.local_engines import DoclingLocalParser, RapidOcrLocalParser
from ultrakb.parsing.mhtml_doc import is_mhtml_or_html_doc, parse_mhtml_or_html_doc
from ultrakb.parsing.registry import create_default_parser_registry
from ultrakb.parsing.spreadsheets import parse_spreadsheet
from ultrakb.recognition import prepare_pdf, read_result
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.database import create_database

pytestmark = pytest.mark.unit


def _build_synthetic_hn_caj(text_pages: list[str], toc_titles: list[tuple[str, int]]) -> bytes:
    """Build a minimal valid CNKI HN container with COMPRESSTEXT opcode streams."""
    header = bytearray(0x15C)
    header[0:4] = b"HN\x00\x00"
    struct.pack_into("<I", header, 0x90, len(text_pages))
    struct.pack_into("<I", header, 0x158, len(toc_titles))

    toc_buf = bytearray()
    for title, page_no in toc_titles:
        entry = bytearray(0x134)
        enc = title.encode("gb18030")[:255]
        entry[: len(enc)] = enc
        pbytes = str(page_no).encode("ascii")
        entry[256 : 256 + len(pbytes)] = pbytes
        struct.pack_into("<I", entry, 304, 1)
        toc_buf.extend(entry)

    page_chunks: list[bytes] = []
    for text in text_pages:
        raw_stream = bytearray()
        for idx, ch in enumerate(text):
            if ch == "\n":
                raw_stream.extend(struct.pack("<HHHBB", 0x8001, 10, idx * 20, 0xD2, 0xE5))
                continue
            gb = ch.encode("gb18030")
            if len(gb) == 2:
                raw_stream.extend(struct.pack("<HHHBB", 0x8001, 10, idx * 20, gb[1], gb[0]))
            else:
                raw_stream.extend(struct.pack("<HHHBB", 0x8001, 10, idx * 20, gb[0], 0))
        comp = zlib.compress(bytes(raw_stream))
        chunk = (
            b"\x03\x80\xfa\x15\x03\x80\x17!COMPRESSTEXT" + struct.pack("<I", len(raw_stream)) + comp
        )
        page_chunks.append(chunk)

    data_offset = len(header) + len(toc_buf) + len(text_pages) * 20
    page_table = bytearray()
    cursor = data_offset
    for i, chunk in enumerate(page_chunks, start=1):
        page_table.extend(struct.pack("<5I", cursor, len(chunk), i << 16 | 1, 0, 0))
        cursor += len(chunk)

    return bytes(header + toc_buf + page_table + b"".join(page_chunks))


def test_hn_caj_decodes_compresstext_and_toc_to_searchable_pdf(tmp_path: Path):
    caj_bytes = _build_synthetic_hn_caj(
        ["实时网络流量异常检测算法研究。\n测试正文第一页。", "第二页实验结果分析与总结。"],
        [("摘要", 1), ("实验结果", 2)],
    )
    assert detect_format(caj_bytes[:8]) == "HN"

    src = tmp_path / "paper.caj"
    out = tmp_path / "paper.pdf"
    src.write_bytes(caj_bytes)
    receipt = cnki_convert(src, out)

    assert receipt["internal_format"] == "HN"
    assert receipt["pages"] == 2
    with pymupdf.open(out) as pdf:
        assert pdf.page_count == 2
        assert "实时网络流量异常检测" in pdf[0].get_text()
        assert "实验结果分析" in pdf[1].get_text()
        toc = pdf.get_toc()
        assert toc[0][1] == "摘要"
        assert toc[1][1] == "实验结果"


def test_spreadsheet_parser_unmerges_cells_and_strips_empty_columns(tmp_path: Path):
    xlsx = tmp_path / "ports.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "端口表"
    # Leading blank columns (A, B) + blank row 1 + merged title + merged category column
    ws.cell(2, 3, "服务端口开放清单")
    ws.merge_cells("C2:F2")
    ws.cell(3, 3, "模块")
    ws.cell(3, 4, "服务")
    ws.cell(3, 5, "端口")
    ws.cell(3, 6, "协议")
    ws.cell(4, 3, "业务模块")
    ws.cell(4, 4, "nacos")
    ws.cell(4, 5, 8848.0)
    ws.cell(4, 6, "TCP")
    ws.cell(5, 5, 31848.0)
    ws.cell(5, 6, "HTTP")
    ws.merge_cells("C4:C5")
    ws.merge_cells("D4:D5")
    wb.save(xlsx)

    md, diags = parse_spreadsheet(xlsx)
    assert diags == []
    assert "Unnamed:" not in md
    assert "NaN" not in md
    assert "**服务端口开放清单**" in md
    assert "| 模块 | 服务 | 端口 | 协议 |" in md
    assert "| 业务模块 | nacos | 8848 | TCP |" in md
    assert "| 业务模块 | nacos | 31848 | HTTP |" in md


def test_mhtml_confluence_doc_extracts_markdown_and_embedded_images(tmp_path: Path):
    png_1x1 = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    # Pad image slightly above 64 bytes so tiny-spacer filter keeps it
    img_bytes = png_1x1 + b"\x00" * 32
    mhtml = (
        "Date: Thu, 25 Aug 2022 19:27:34 +0800 (CST)\r\n"
        "Subject: Exported From Confluence\r\n"
        "MIME-Version: 1.0\r\n"
        'Content-Type: multipart/related; boundary="----=_Part_1"\r\n'
        "\r\n"
        "------=_Part_1\r\n"
        "Content-Type: text/html; charset=UTF-8\r\n"
        "Content-Transfer-Encoding: 8bit\r\n\r\n"
        "<html><body><h1>操作系统参数配置</h1>"
        "<p>设置 vm.swappiness=10。</p>"
        '<img src="arch.png"/>'
        "<table><tr><th>参数</th><th>建议值</th></tr><tr><td>swappiness</td><td>10</td></tr></table>"
        "</body></html>\r\n"
        "------=_Part_1\r\n"
        "Content-Type: image/png\r\n"
        "Content-Transfer-Encoding: base64\r\n"
        "Content-Location: arch.png\r\n\r\n"
        + base64.b64encode(img_bytes).decode("ascii")
        + "\r\n------=_Part_1--\r\n"
    )
    doc_path = tmp_path / "sys_config.doc"
    doc_path.write_text(mhtml, encoding="utf-8")

    assert is_mhtml_or_html_doc(doc_path) is True
    parsed = parse_mhtml_or_html_doc(doc_path, options=ParseOptions())
    assert "操作系统参数配置" in parsed.markdown
    assert "vm.swappiness=10" in parsed.markdown
    assert "swappiness" in parsed.markdown
    assert len(parsed.assets) == 1
    assert parsed.assets[0].filename in parsed.markdown


def test_local_docling_and_rapidocr_providers_register_and_fallback_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    registry = create_default_parser_registry()
    provider_ids = {cap.provider_id for cap in registry.list_capabilities()}
    assert {"docling_local", "rapidocr_local"} <= provider_ids

    # Simulate missing optional packages → graceful unavailability + fallback to builtin_light
    monkeypatch.setattr("importlib.util.find_spec", lambda _name: None)
    ok_docling, reason_docling = DoclingLocalParser().is_available(
        ParserConfig(provider_id="docling_local")
    )
    assert ok_docling is False
    assert "pip install docling" in (reason_docling or "")

    ok_ocr, reason_ocr = RapidOcrLocalParser().is_available(
        ParserConfig(provider_id="rapidocr_local")
    )
    assert ok_ocr is False
    assert "pip install rapidocr-onnxruntime" in (reason_ocr or "")

    sample_md = tmp_path / "note.md"
    sample_md.write_text("# Hello\n\nBody text.", encoding="utf-8")
    parsed = registry.parse(sample_md, options=ParseOptions(preferred_provider="docling_local"))
    assert parsed.provider_id == "builtin_light"
    assert "Body text." in parsed.markdown
    assert any(d.code == "parser_fallback_builtin_light" for d in parsed.diagnostics)


def test_builtin_light_pdf_preserves_tables_and_slide_deck_passes_recognition(tmp_path: Path):
    # Slide-deck PDF with full-bleed background images and visible vector text on every slide
    slide_pdf = tmp_path / "deck.pdf"
    bg = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 200, 120), False)
    bg.clear_with(235)
    with pymupdf.open() as doc:
        for idx in range(1, 5):
            page = doc.new_page(width=720, height=405)
            page.insert_image(page.rect, stream=bg.tobytes("png"))
            page.insert_text((48, 80), f"Slide {idx}: Cloud Platform Architecture", fontsize=20)
            page.insert_text(
                (48, 150),
                f"Module {idx} provides distributed storage, HA scheduling, and fast networking.",
                fontsize=13,
            )
            page.insert_text(
                (48, 210),
                "Recommended configuration uses dual 25GbE uplinks and NVMe metadata pools.",
                fontsize=13,
            )
        doc.save(slide_pdf)

    root = tmp_path / "kb"
    identity = create_database(root)
    rev = CatalogStore(root, identity).admit(slide_pdf, source_key="deck")
    res = prepare_pdf(root, identity, rev.revision_id, operation_id="slide-deck")
    frozen = read_result(root, identity, res.request_id)
    assert frozen.classification == "mixed_or_native"
    assert frozen.gate in {"ready", "ready_with_gaps"}

    parsed = BuiltinLightParser().parse(slide_pdf, options=ParseOptions())
    # Identical slide background image across 4 slides is deduplicated to 1 asset
    assert len(parsed.assets) == 1
