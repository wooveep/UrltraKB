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


def test_mhtml_magic_byte_sniffing_extracts_octet_stream_confluence_screenshots(tmp_path: Path):
    png_1x1 = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    img_bytes = png_1x1 + b"\x00" * 32
    mhtml = (
        "Date: Tue, 23 Aug 2022 16:30:05 +0800 (CST)\r\n"
        "Subject: Exported From Confluence\r\n"
        "MIME-Version: 1.0\r\n"
        'Content-Type: multipart/related; boundary="----=_Part_2"\r\n'
        "\r\n"
        "------=_Part_2\r\n"
        "Content-Type: text/html; charset=UTF-8\r\n\r\n"
        '<html><body><h1>SystemdCgroup</h1><img src="f4cf35ce0c001656"/></body></html>\r\n'
        "------=_Part_2\r\n"
        "Content-Type: application/octet-stream\r\n"
        "Content-Transfer-Encoding: base64\r\n"
        "Content-Location: file:///C:/f4cf35ce0c001656\r\n\r\n"
        + base64.b64encode(img_bytes).decode("ascii")
        + "\r\n------=_Part_2--\r\n"
    )
    doc_path = tmp_path / "systemd.doc"
    doc_path.write_text(mhtml, encoding="utf-8")

    parsed = parse_mhtml_or_html_doc(doc_path, options=ParseOptions())
    assert len(parsed.assets) == 1
    assert parsed.assets[0].media_type == "image/png"
    assert parsed.assets[0].filename == "mhtml_img_001.png"
    assert "mhtml_img_001.png" in parsed.markdown


def test_post_parse_cleaner_strips_headers_footers_toc_dots_and_merges_cjk_wraps():
    from ultrakb.parsing.cleaner import clean_pages_markdown

    pages = [
        (
            "CNware WinStack 最佳实践\n第 1 页\n\n"
            "# 目录\n1.1 集群规划............... 5\n\n©云宏信息科技"
        ),
        (
            "CNware WinStack 最佳实践\n第 2 页\n\n"
            "随着云计算的高速发展，各种网络\n应用层出不穷，系统稳定性越来越\n重要。\n\n"
            "```bash\necho keep\n  indented\n```\n\n©云宏信息科技"
        ),
        (
            "CNware WinStack 最佳实践\n第 3 页\n\n"
            "<table>\n<tr><td>A</td><td>B</td></tr>\n</table>\n\n©云宏信息科技"
        ),
        "CNware WinStack 最佳实践\n第 4 页\n\n总结与建议内容。\n\n©云宏信息科技",
    ]
    cleaned, stats = clean_pages_markdown(pages)
    assert stats.headers_footers_removed >= 8
    assert stats.toc_dots_compressed == 1
    assert stats.soft_wraps_merged >= 2
    assert "云宏信息科技" not in "\n".join(cleaned)
    assert "1.1 集群规划 — 5" in cleaned[0]
    assert "随着云计算的高速发展，各种网络应用层出不穷，系统稳定性越来越重要。" in cleaned[1]
    assert "```bash\necho keep\n  indented\n```" in cleaned[1]
    assert "<table>\n<tr><td>A</td><td>B</td></tr>\n</table>" in cleaned[2]


def test_spreadsheet_sparse_form_renders_key_value_sections_without_placeholder_columns(
    tmp_path: Path,
):
    xlsx = tmp_path / "form.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "项目汇总"
    ws.cell(1, 2, "项目数据汇总表")
    ws.merge_cells("B1:H1")
    ws.cell(3, 5, "填写人")
    ws.cell(3, 6, "张三")
    ws.cell(3, 7, "填写日期")
    ws.cell(3, 8, "2024-05-01")
    ws.cell(4, 2, "项目基本信息")
    ws.cell(5, 2, "项目名称")
    ws.cell(5, 3, "数仓升级")
    ws.cell(5, 4, "团队人数")
    ws.cell(5, 5, 10)
    wb.save(xlsx)

    md, _ = parse_spreadsheet(xlsx)
    assert "| 列1 |" not in md
    assert "**填写人**：张三" in md
    assert "### 项目基本信息" in md
    assert "**项目名称**：数仓升级" in md


def test_image_ocr_annotation_and_rapidocr_recognition_bridge(tmp_path: Path):
    from ultrakb.parsing.contracts import ExtractedAsset, LayoutMode, ParsedDocument, ParsedPage
    from ultrakb.parsing.image_ocr import annotate_document_images
    from ultrakb.recognition.models import RecognitionSettings
    from ultrakb.recognition.rapidocr_bridge import RapidOcrRecognitionAdapter

    # 1. Image OCR annotation skips tiny icons and annotates diagrams with text
    big_pix = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 240, 160), False)
    big_pix.clear_with(255)
    big_png = big_pix.tobytes("png")
    tiny_pix = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 24, 24), False)
    tiny_pix.clear_with(200)
    tiny_png = tiny_pix.tobytes("png")

    doc = ParsedDocument(
        markdown="架构如下：\n\n![arch](diagram.png)\n\n![icon](tiny.png)",
        pages=(
            ParsedPage(
                page_number=1,
                markdown="架构如下：\n\n![arch](diagram.png)\n\n![icon](tiny.png)",
                text="架构如下：",
            ),
        ),
        assets=(
            ExtractedAsset(
                asset_id="a1",
                media_type="image/png",
                filename="diagram.png",
                sha256="1" * 64,
                data=big_png,
                width=240,
                height=160,
            ),
            ExtractedAsset(
                asset_id="a2",
                media_type="image/png",
                filename="tiny.png",
                sha256="2" * 64,
                data=tiny_png,
                width=24,
                height=24,
            ),
        ),
        layout_mode=LayoutMode.FIXED_LAYOUT,
        provider_id="builtin_light",
    )
    annotated = annotate_document_images(
        doc,
        ocr_fn=lambda _raw: ["管理网段 10.0.1.0/24", "存储网段 10.0.2.0/24"],
    )
    assert annotated.metadata["image_ocr_annotated"] == 1
    assert "> [图示文字] 管理网段 10.0.1.0/24 存储网段 10.0.2.0/24" in annotated.markdown
    assert annotated.pages[0].markdown.count("[图示文字]") == 1

    # 2. RapidOcrRecognitionAdapter plugs directly into prepare_pdf() for scanned PDFs
    scan_pdf = tmp_path / "scan_only.pdf"
    scan_img = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 300, 400), False)
    scan_img.clear_with(245)
    scan_img.set_pixel(100, 100, (10, 10, 10))
    with pymupdf.open() as pdf:
        pg = pdf.new_page(width=595, height=842)
        pg.insert_image(pg.rect, stream=scan_img.tobytes("png"))
        pdf.save(scan_pdf)

    root = tmp_path / "scan_kb"
    identity = create_database(root)
    rev = CatalogStore(root, identity).admit(scan_pdf, source_key="scan_only")
    fake_adapter = RapidOcrRecognitionAdapter(
        engine_factory=lambda: (
            lambda _pixels: (
                [[None, "系统配置建议：主备管理节点分离部署。", 0.98]],
                [0.05],
            )
        )
    )
    res = prepare_pdf(
        root,
        identity,
        rev.revision_id,
        operation_id="rapidocr-bridge-test",
        settings=RecognitionSettings(ocr="auto"),
        ocr=fake_adapter,
    )
    frozen = read_result(root, identity, res.request_id)
    assert frozen.classification == "scan_only"
    assert frozen.gate == "ready"
    assert any("主备管理节点分离部署" in ev.text for ev in frozen.evidence)


def test_recognition_prepare_pdf_cleans_headers_footers_and_preserves_tables(tmp_path: Path):
    from ultrakb.recognition import project_result
    from ultrakb.recognition.models import RecognitionSettings
    from ultrakb.recognition.projection import native_pages, normalized_selection

    pdf_path = tmp_path / "manual.pdf"
    with pymupdf.open() as pdf:
        for i in range(1, 5):
            pg = pdf.new_page(width=595, height=842)
            pg.insert_text((50, 40), "CNware WinStack Best Practices", fontsize=9)
            if i == 1:
                pg.insert_text((50, 120), "1.1 Overview ............... 12", fontsize=11)
                pg.insert_text(
                    (50, 160),
                    "This manual describes production cluster sizing. "
                    "Validate all limits before deployment.",
                    fontsize=11,
                )
            elif i == 2:
                # Draw a 3x3 bordered table so native_pdf_blocks emits <table>
                xs = [50, 180, 340, 500]
                ys = [120, 150, 180, 210]
                for x in xs:
                    pg.draw_line((x, ys[0]), (x, ys[-1]))
                for y in ys:
                    pg.draw_line((xs[0], y), (xs[-1], y))
                rows = [
                    ["Module", "Feature", "Status"],
                    ["Storage", "NVMe Cache", "Enabled"],
                    ["Network", "Bond LACP", "Enabled"],
                ]
                for r_idx, row in enumerate(rows):
                    for c_idx, cell in enumerate(row):
                        pg.insert_text((xs[c_idx] + 6, ys[r_idx] + 20), cell, fontsize=10)
                pg.insert_text(
                    (50, 260),
                    "All modules pass integration checks. Refer to the table above for defaults.",
                    fontsize=11,
                )
            else:
                pg.insert_text(
                    (50, 140),
                    f"Section {i} operational guidance. Keep redundant management nodes isolated.",
                    fontsize=11,
                )
            pg.insert_text((50, 810), "Copyright Acme Corp", fontsize=9)
            pg.insert_text((520, 810), f"Page {i} of 4", fontsize=9)
        pdf.save(pdf_path)

    root = tmp_path / "pdf_clean_kb"
    identity = create_database(root)
    rev = CatalogStore(root, identity).admit(pdf_path, source_key="manual")
    res = prepare_pdf(
        root,
        identity,
        rev.revision_id,
        operation_id="pdf-clean-table-test",
        settings=RecognitionSettings(ocr="off"),
    )
    frozen = read_result(root, identity, res.request_id)
    projection = project_result(frozen)
    assert "Copyright Acme Corp" not in projection.text
    assert "CNware WinStack Best Practices" not in projection.text
    assert "1.1 Overview — 12" in projection.text
    assert "<table" in projection.text
    assert "NVMe Cache" in projection.text
    # Strict recognition projection invariant must remain 100% intact
    pages_payload = native_pages(frozen, res.manifest_digest, "manual")
    selected = normalized_selection(pages_payload, projection.text)
    assert selected is not None
    assert selected["content"] == projection.text


def test_cleaner_preserves_standalone_section_headings():
    from ultrakb.parsing.cleaner import clean_markdown_text

    raw = (
        "实时网络流量异常检测算法研究和系统实现\n"
        "摘要\n"
        "近年来随着互联网的快速发展，网络\n"
        "流量异常检测变得越来越重要。"
    )
    cleaned, _ = clean_markdown_text(raw)
    lines = [ln for ln in cleaned.splitlines() if ln.strip()]
    assert lines[0] == "实时网络流量异常检测算法研究和系统实现"
    assert lines[1] == "摘要"
    assert lines[2] == "近年来随着互联网的快速发展，网络流量异常检测变得越来越重要。"


def test_spreadsheet_form_does_not_mispair_symmetric_column_headers(tmp_path: Path):
    xlsx = tmp_path / "symmetric_form.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "成本汇总"
    ws.cell(1, 5, "填写人")
    ws.cell(1, 6, "张三")
    ws.cell(2, 1, "项目成本")
    ws.cell(3, 2, "生产成本（人时）")
    ws.cell(3, 4, "验证成本（人时）")
    ws.cell(4, 2, "计划")
    ws.cell(4, 3, "实际")
    wb.save(xlsx)

    md, _ = parse_spreadsheet(xlsx)
    assert "**填写人**：张三" in md
    assert "**计划**：实际" not in md
    assert "**生产成本（人时）**：验证成本（人时）" not in md
    assert "- 计划 ｜ 实际" in md


def test_connection_failure_classifies_model_rejection_bad_request_as_model():
    from ultrakb.application.connection_failures import connection_failure

    class BadRequestError(Exception):
        status_code = 400

    err = BadRequestError(
        "The supported API model names are deepseek-flash, deepseek-v4-pro, "
        "but you passed deepseek-v4.1-flash-1017."
    )
    failure = connection_failure(err)
    assert failure.code == "model"
    assert failure.stops_batch is True
    assert "deepseek-v4.1-flash-1017" not in failure.message


def test_embedded_docx_ole_lowercase_package_gbk_filename_and_ops_scripts(tmp_path: Path):
    import struct
    from types import SimpleNamespace
    from zipfile import ZipFile

    from ultrakb.pending.budget import DiscoveryMeter
    from ultrakb.pending.compound import extract_ole10_filename, native_payload
    from ultrakb.pending.formats import recognize

    # 1. Verify GB18030 Chinese filename decoding in Ole10Native
    gbk_name = "从主机中分离 GPU.pdf".encode("gb18030")
    body = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
    inner_ole10 = (
        b"\x02\x00"
        + gbk_name
        + b"\x00"
        + b"C:\\docs\\gpu.pdf\x00"
        + b"\x00" * 8
        + b"C:\\tmp\\gpu.pdf\x00"
        + struct.pack("<I", len(body))
        + body
    )
    ole10_stream = struct.pack("<I", len(inner_ole10)) + inner_ole10
    extracted_payload, extracted_name = native_payload(ole10_stream)
    assert extracted_payload == body
    assert extracted_name == "从主机中分离 GPU.pdf"

    # 2. Verify plain-text ops scripts (.sh / .mib / .yaml) are recognized as txt
    budget = SimpleNamespace(
        max_decompressed_bytes=10 * 1024 * 1024,
        max_discovery_seconds=10.0,
    )
    meter = DiscoveryMeter(
        SimpleNamespace(budget=budget, decompressed_bytes=0, discovery_seconds=0.0),
        lambda: None,
    )
    sh_bytes = b"#!/bin/bash\necho 'clear node'\n"
    rec_data, ext, outcome, diag = recognize(sh_bytes, "clear_node.sh", meter)
    assert (rec_data, ext, outcome, diag) == (sh_bytes, "txt", "recovered", None)

    mib_bytes = b"WINHONG-MIB DEFINITIONS ::= BEGIN\nEND\n"
    _, mib_ext, mib_outcome, mib_diag = recognize(mib_bytes, "WINHONG-SNMP.mib", meter)
    assert (mib_ext, mib_outcome, mib_diag) == ("txt", "recovered", None)

    # 3. Verify lowercase 'package' OLE stream in real sample or synthetic CFB (if sample exists)
    sample = Path("examples/docs/OCloudView部署手册_V10.3.docx")
    if sample.is_file():
        with ZipFile(sample) as zf:
            ole3 = zf.read("word/embeddings/oleObject3.bin")
            ole1 = zf.read("word/embeddings/oleObject1.bin")
        assert extract_ole10_filename(ole1) == "从主机中分离 GPU.pdf"
        rec3, ext3, out3, diag3 = recognize(ole3, "word/embeddings/oleObject3.bin", meter)
        assert (ext3, out3, diag3) == ("docx", "recovered", None)
        assert rec3.startswith(b"PK")


def test_builtin_light_docx_extracts_missing_word_textboxes(tmp_path: Path):
    from zipfile import ZipFile

    from ultrakb.parsing.builtin_light import _extract_docx_missing_textboxes

    docx = tmp_path / "textbox.docx"
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        "<w:p><w:r><w:t>Main body paragraph</w:t></w:r></w:p>"
        "<w:p><w:r><w:drawing><w:txbxContent>"
        "<w:p><w:r><w:t>日期：2024-03-15 版本：V9.3.1</w:t></w:r></w:p>"
        "</w:txbxContent></w:drawing></w:r></w:p>"
        "<w:p><w:r><w:pict><w:txbxContent>"
        "<w:p><w:r><w:t>日期：2024-03-15 版本：V9.3.1</w:t></w:r></w:p>"
        "</w:txbxContent></w:pict></w:r></w:p>"
        "</w:body></w:document>"
    )
    with ZipFile(docx, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)

    enriched = _extract_docx_missing_textboxes(docx, "Main body paragraph")
    assert "### 文本框内容" in enriched
    assert enriched.count("日期：2024-03-15 版本：V9.3.1") == 1


def test_pdf_compilation_executor_does_not_apply_ocr_deadline_when_ocr_and_vision_off(
    tmp_path: Path,
):
    from ultrakb.config import save_config
    from ultrakb.config_snapshot import read_snapshot
    from ultrakb.llm_execution import executor_from_snapshot

    kb_off = tmp_path / "kb_off"
    create_database(kb_off)
    save_config(
        kb_off / ".ultrakb/config.yaml",
        {
            "model": "openai/gpt-4o-mini",
            "ocr": {"mode": "off"},
            "vision": {"enabled": False},
        },
    )
    snap_off = read_snapshot(kb_off)
    exec_off = executor_from_snapshot(snap_off, lambda: False, recognition=True)
    assert exec_off.policy.deadline is None

    kb_on = tmp_path / "kb_on"
    create_database(kb_on)
    save_config(
        kb_on / ".ultrakb/config.yaml",
        {
            "model": "openai/gpt-4o-mini",
            "ocr": {"mode": "auto", "limits": {"max_seconds": 120.0}},
            "vision": {"enabled": False},
        },
    )
    snap_on = read_snapshot(kb_on)
    exec_on = executor_from_snapshot(snap_on, lambda: False, recognition=True)
    assert exec_on.policy.deadline is not None
