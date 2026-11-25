"""Built-in lightweight document parser with zero heavy external dependencies.

Uses ``pymupdf`` for per-page PDF text, heading heuristics, and embedded image
extraction; ``markitdown`` + OOXML ZIP media extraction for Office documents;
and ``BeautifulSoup`` / ``markdownify`` / resilient encoding fallbacks for HTML,
Markdown, TXT, CSV, and XML.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import logging
import mimetypes
import re
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf

from ultrakb.locks import atomic_write_bytes
from ultrakb.parsing.chunking import (
    LOGICAL_CHUNK_MAX_CHARS,
    LOGICAL_CHUNK_MIN_CHARS,
    LONG_MARKDOWN_CHUNK_THRESHOLD,
    build_logical_pages,
    chunk_long_markdown,
)
from ultrakb.parsing.contracts import (
    ExtractedAsset,
    LayoutMode,
    ParsedDocument,
    ParsedPage,
    ParseOptions,
    ParserCapabilities,
    ParserConfig,
)
from ultrakb.validation_policy import (
    DEFAULT_FALLBACK_ENCODINGS,
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationMode,
    ValidationSeverity,
)

logger = logging.getLogger(__name__)

_MIN_IMAGE_DIM = 32
_MEDIA_PREFIXES = ("word/media/", "ppt/media/", "xl/media/")
_DATA_URI_RE = re.compile(r"!\[([^\]]*)\]\(data:image/([a-zA-Z0-9.+-]+);base64,([^)]+)\)")


def _decode_bytes(
    raw: bytes,
    source_path: Path,
    *,
    strict: bool,
) -> tuple[str, list[DiagnosticItem], str]:
    diagnostics: list[DiagnosticItem] = []
    for encoding in DEFAULT_FALLBACK_ENCODINGS:
        try:
            text = raw.decode(encoding)
            if encoding != "utf-8":
                diagnostics.append(
                    DiagnosticItem(
                        code="text_encoding_fallback",
                        severity=ValidationSeverity.AUTO_REPAIRED,
                        stage=PipelineStage.PARSING.value,
                        message=f"文件非 UTF-8 编码，已自动使用 {encoding} 解码",
                        target_path=str(source_path),
                        repair_action=f"decoded_with_{encoding}",
                        recoverable=False,
                        suggested_action=SuggestedAction.NONE.value,
                    )
                )
            return text, diagnostics, encoding
        except UnicodeDecodeError:
            continue
    if strict:
        raise ValueError(f"Unable to decode {source_path.name} losslessly in strict mode")
    text = raw.decode("utf-8", errors="replace")
    diagnostics.append(
        DiagnosticItem(
            code="text_encoding_lossy_replace",
            severity=ValidationSeverity.SOFT_WARNING,
            stage=PipelineStage.PARSING.value,
            message="文件包含无法识别的字节序列，已使用替换字符继续导入",
            target_path=str(source_path),
            repair_action="utf8_replace_errors",
            recoverable=False,
            suggested_action=SuggestedAction.NONE.value,
        )
    )
    return text, diagnostics, "utf-8-replace"


def _persist_asset(
    asset_id: str,
    filename: str,
    media_type: str,
    data: bytes,
    *,
    page_number: int | None = None,
    width: int | None = None,
    height: int | None = None,
    output_dir: Path | None = None,
) -> ExtractedAsset:
    digest = hashlib.sha256(data).hexdigest()
    storage_path: Path | None = None
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        storage_path = output_dir / filename
        atomic_write_bytes(storage_path, data)
    return ExtractedAsset(
        asset_id=asset_id,
        media_type=media_type,
        filename=filename,
        page_number=page_number,
        sha256=digest,
        storage_path=storage_path,
        data=None if storage_path is not None else data,
        width=width,
        height=height,
    )


def _extract_docx_missing_textboxes(source_path: Path, markdown: str) -> str:
    """Append unique Word ``w:txbxContent`` textbox blocks missed by MarkItDown/mammoth."""
    if not zipfile.is_zipfile(source_path):
        return markdown
    try:
        from defusedxml.ElementTree import fromstring

        with zipfile.ZipFile(source_path, "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return markdown
            root = fromstring(zf.read("word/document.xml"), forbid_dtd=True)
    except Exception:
        return markdown

    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    compact_md = " ".join(markdown.split())
    missing: list[str] = []
    seen: set[str] = set()
    for txbx in root.findall(".//w:txbxContent", ns):
        lines = [
            "".join(t.text or "" for t in para.findall(".//w:t", ns)).strip()
            for para in txbx.findall(".//w:p", ns)
        ]
        block = "\n".join(line for line in lines if line).strip()
        if not block:
            continue
        compact_block = " ".join(block.split())
        if compact_block in seen or compact_block in compact_md:
            continue
        seen.add(compact_block)
        missing.append(block)
    if not missing:
        return markdown
    supplement = "\n\n".join(missing)
    return f"{markdown}\n\n---\n\n### 文本框内容\n\n{supplement}" if markdown else supplement


def _extract_ooxml_media(
    source_path: Path,
    *,
    output_dir: Path | None,
    seen_hashes: dict[str, str] | None = None,
) -> tuple[list[ExtractedAsset], list[DiagnosticItem]]:
    assets: list[ExtractedAsset] = []
    diagnostics: list[DiagnosticItem] = []
    if not zipfile.is_zipfile(source_path):
        return assets, diagnostics
    hash_map = seen_hashes if seen_hashes is not None else {}
    try:
        with zipfile.ZipFile(source_path, "r") as zf:
            counter = 0
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name_lower = info.filename.lower()
                if not any(name_lower.startswith(prefix) for prefix in _MEDIA_PREFIXES):
                    continue
                data = zf.read(info)
                if not data or len(data) < 64:
                    continue
                digest = hashlib.sha256(data).hexdigest()
                if digest in hash_map:
                    continue
                counter += 1
                basename = Path(info.filename).name
                media_type = mimetypes.guess_type(basename)[0] or "application/octet-stream"
                asset_id = f"office_img_{counter:03d}"
                filename = f"{asset_id}_{basename}"
                hash_map[digest] = filename
                assets.append(
                    _persist_asset(
                        asset_id,
                        filename,
                        media_type,
                        data,
                        output_dir=output_dir,
                    )
                )
    except Exception as exc:
        diagnostics.append(
            DiagnosticItem(
                code="office_asset_extract_failed",
                severity=ValidationSeverity.SOFT_WARNING,
                stage=PipelineStage.PARSING.value,
                message=f"提取 Office 嵌入图片失败，已保留正文：{exc}",
                target_path=str(source_path),
                recoverable=False,
                suggested_action=SuggestedAction.NONE.value,
            )
        )
    return assets, diagnostics


def _extract_markdown_data_uris(
    markdown: str,
    *,
    output_dir: Path | None,
    start_index: int = 0,
    seen_hashes: dict[str, str] | None = None,
) -> tuple[str, list[ExtractedAsset]]:
    assets: list[ExtractedAsset] = []
    counter = start_index
    hash_map = seen_hashes if seen_hashes is not None else {}

    def _replace(match: re.Match[str]) -> str:
        nonlocal counter
        alt, ext, b64 = match.group(1), match.group(2).lower(), match.group(3)
        try:
            data = base64.b64decode(b64, validate=True)
            if not data:
                return match.group(0)
        except Exception:
            return "[嵌入图片解码失败]"
        digest = hashlib.sha256(data).hexdigest()
        if digest in hash_map:
            return f"![{alt}]({hash_map[digest]})"
        counter += 1
        ext_clean = {"svg+xml": "svg", "jpeg": "jpg"}.get(ext, ext)
        asset_id = f"img_{counter:03d}"
        filename = f"{asset_id}.{ext_clean}"
        hash_map[digest] = filename
        assets.append(
            _persist_asset(
                asset_id,
                filename,
                f"image/{ext}",
                data,
                output_dir=output_dir,
            )
        )
        return f"![{alt}]({filename})"

    rewritten = _DATA_URI_RE.sub(_replace, markdown)
    return rewritten, assets


def _dominant_font_size(blocks: list[dict[str, Any]]) -> float:
    sizes: Counter[float] = Counter()
    for block in blocks:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", ()):
            for span in line.get("spans", ()):
                text = str(span.get("text", "")).strip()
                size = span.get("size")
                if text and isinstance(size, (int, float)) and size > 0:
                    sizes[round(float(size), 1)] += len(text)
    if not sizes:
        return 11.0
    return sizes.most_common(1)[0][0]


def _format_pdf_text_block(block: dict[str, Any], body_size: float) -> tuple[str, str]:
    if block.get("source_role") == "table":
        raw_lines = [
            "".join(str(span.get("text", "")) for span in line.get("spans", ()))
            for line in block.get("lines", ())
        ]
        table_html = "\n".join(line for line in raw_lines if line.strip()).strip()
        return table_html, table_html
    md_lines: list[str] = []
    plain_lines: list[str] = []
    for line in block.get("lines", ()):
        spans = line.get("spans", ())
        text = "".join(str(span.get("text", "")) for span in spans).strip()
        if not text:
            continue
        plain_lines.append(text)
        max_size = max(
            (float(span.get("size", body_size)) for span in spans if span.get("text", "").strip()),
            default=body_size,
        )
        if max_size >= body_size * 1.45 and len(text) <= 140:
            md_lines.append(f"# {text}")
        elif max_size >= body_size * 1.2 and len(text) <= 160:
            md_lines.append(f"## {text}")
        else:
            md_lines.append(text)
    return "\n".join(md_lines), "\n".join(plain_lines)


def _format_csv_markdown(text: str) -> str:
    rows = [row for row in csv.reader(io.StringIO(text)) if any(cell.strip() for cell in row)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    normalized = [r + [""] * (width - len(r)) for r in rows]
    header = "| " + " | ".join(cell.replace("|", "\\|").strip() for cell in normalized[0]) + " |"
    sep = "| " + " | ".join("---" for _ in range(width)) + " |"
    body = [
        "| " + " | ".join(cell.replace("|", "\\|").strip() for cell in row) + " |"
        for row in normalized[1:]
    ]
    return "\n".join([header, sep, *body])


class BuiltinLightParser:
    """Zero-heavy-dependency built-in parser supporting PDF, Office, HTML, and text."""

    capabilities = ParserCapabilities(
        provider_id="builtin_light",
        extensions=(
            ".pdf",
            ".docx",
            ".doc",
            ".pptx",
            ".ppt",
            ".xlsx",
            ".xls",
            ".md",
            ".markdown",
            ".txt",
            ".html",
            ".htm",
            ".csv",
            ".xml",
        ),
        supports_layout_pdf=True,
        supports_ocr=False,
        requires_network=False,
        display_name="内置轻量解析器 (PyMuPDF + MarkItDown)",
        priority=10,
    )

    def is_available(self, config: ParserConfig) -> tuple[bool, str | None]:
        if not config.enabled:
            return False, "provider disabled in configuration"
        return True, None

    def parse(self, source_path: Path, *, options: ParseOptions) -> ParsedDocument:
        path = Path(source_path)
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(f"Source file not found: {path}")
        ext = path.suffix.lower()
        if ext == ".pdf":
            return self._parse_pdf(path, options=options)
        if ext in {".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls"}:
            return self._parse_office(path, options=options)
        if ext in {".html", ".htm"}:
            return self._parse_html(path, options=options)
        return self._parse_text(path, options=options)

    def _parse_pdf(self, path: Path, *, options: ParseOptions) -> ParsedDocument:
        from ultrakb.pdf_layout import native_pdf_blocks

        diagnostics: list[DiagnosticItem] = []
        pages: list[ParsedPage] = []
        assets: list[ExtractedAsset] = []
        seen_img_hashes: dict[str, str] = {}
        strict = options.validation_mode is ValidationMode.STRICT
        img_counter = 0

        with pymupdf.open(str(path)) as doc:
            if doc.needs_pass:
                raise ValueError(f"PDF is password-protected: {path.name}")
            if doc.page_count < 1:
                raise ValueError(f"PDF has no pages: {path.name}")
            start_page = options.page_range[0] if options.page_range else 1
            end_page = (
                min(options.page_range[1], doc.page_count) if options.page_range else doc.page_count
            )
            if options.max_pages is not None:
                end_page = min(end_page, start_page + options.max_pages - 1)

            for page_num in range(start_page, end_page + 1):
                try:
                    page = doc[page_num - 1]
                    blocks = native_pdf_blocks(page)
                    body_size = _dominant_font_size(blocks)
                    md_parts: list[str] = []
                    text_parts: list[str] = []
                    page_asset_ids: list[str] = []
                    has_images = False

                    for block in blocks:
                        btype = block.get("type")
                        if btype == 0:
                            md_part, plain_part = _format_pdf_text_block(block, body_size)
                            if md_part:
                                md_parts.append(md_part)
                            if plain_part:
                                text_parts.append(plain_part)
                        elif btype == 1:
                            width = int(block.get("width", 0) or 0)
                            height = int(block.get("height", 0) or 0)
                            image_bytes = block.get("image")
                            if width < _MIN_IMAGE_DIM or height < _MIN_IMAGE_DIM or not image_bytes:
                                continue
                            has_images = True
                            if options.extract_assets:
                                try:
                                    pix = pymupdf.Pixmap(image_bytes)
                                    if pix.colorspace is not None and pix.colorspace.n > 3:
                                        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                                    png_bytes = pix.tobytes("png")
                                    digest = hashlib.sha256(png_bytes).hexdigest()
                                    if digest in seen_img_hashes:
                                        continue
                                    img_counter += 1
                                    asset_id = f"p{page_num}_img{img_counter}"
                                    filename = f"{asset_id}.png"
                                    seen_img_hashes[digest] = filename
                                    assets.append(
                                        _persist_asset(
                                            asset_id,
                                            filename,
                                            "image/png",
                                            png_bytes,
                                            page_number=page_num,
                                            width=max(1, pix.width),
                                            height=max(1, pix.height),
                                            output_dir=options.asset_output_dir,
                                        )
                                    )
                                    page_asset_ids.append(asset_id)
                                    md_parts.append(f"![image]({filename})")
                                except Exception as exc:
                                    diagnostics.append(
                                        DiagnosticItem(
                                            code="pdf_image_extract_failed",
                                            severity=ValidationSeverity.SOFT_WARNING,
                                            stage=PipelineStage.PARSING.value,
                                            message=(
                                                f"第 {page_num} 页图片提取失败，已跳过该图：{exc}"
                                            ),
                                            target_path=str(path),
                                            recoverable=False,
                                            suggested_action=SuggestedAction.NONE.value,
                                        )
                                    )

                    rect = page.rect
                    pages.append(
                        ParsedPage(
                            page_number=page_num,
                            markdown="\n\n".join(md_parts),
                            text="\n".join(text_parts),
                            width=float(rect.width) if rect.width > 0 else None,
                            height=float(rect.height) if rect.height > 0 else None,
                            ocr_applied=False,
                            has_images=has_images,
                            asset_ids=tuple(page_asset_ids),
                        )
                    )
                except Exception as exc:
                    if strict:
                        raise
                    diagnostics.append(
                        DiagnosticItem(
                            code="pdf_page_parse_failed",
                            severity=ValidationSeverity.SOFT_WARNING,
                            stage=PipelineStage.PARSING.value,
                            message=f"第 {page_num} 页解析失败，已跳过并继续其余页面：{exc}",
                            target_path=str(path),
                            recoverable=True,
                            suggested_action=SuggestedAction.RETRY_ITEM.value,
                        )
                    )

        non_empty_text = any(page.text.strip() for page in pages)
        if not non_empty_text:
            diagnostics.append(
                DiagnosticItem(
                    code="pdf_scan_only_no_ocr",
                    severity=ValidationSeverity.SOFT_WARNING,
                    stage=PipelineStage.PARSING.value,
                    message=(
                        "未检测到 PDF 文本层（可能为全扫描件），"
                        "已仅保留原件；可配置 OCR 解析器后补跑"
                    ),
                    target_path=str(path),
                    recoverable=True,
                    suggested_action=SuggestedAction.CONFIGURE_PARSER.value,
                )
            )
            layout_mode = LayoutMode.RETAINED_ONLY
        else:
            layout_mode = LayoutMode.FIXED_LAYOUT

        markdown = "\n\n---\n\n".join(page.markdown for page in pages if page.markdown.strip())
        parsed = ParsedDocument(
            markdown=markdown,
            pages=tuple(pages),
            assets=tuple(assets),
            layout_mode=layout_mode,
            provider_id=self.capabilities.provider_id,
            diagnostics=tuple(diagnostics),
            metadata={"page_count": len(pages), "source_extension": ".pdf"},
        )
        from ultrakb.parsing.cleaner import clean_parsed_document

        parsed = clean_parsed_document(parsed, target_path=path)
        if options.enable_ocr or bool(options.extra.get("ocr_images")):
            from ultrakb.parsing.image_ocr import annotate_document_images

            parsed = annotate_document_images(parsed)
        return parsed

    def _parse_office(self, path: Path, *, options: ParseOptions) -> ParsedDocument:
        from ultrakb.parsing.mhtml_doc import is_mhtml_or_html_doc, parse_mhtml_or_html_doc
        from ultrakb.parsing.spreadsheets import parse_spreadsheet

        diagnostics: list[DiagnosticItem] = []
        assets: list[ExtractedAsset] = []
        ext = path.suffix.lower()
        strict = options.validation_mode is ValidationMode.STRICT

        # 1. Native merged-cell-aware spreadsheet parser (.xlsx / .xls)
        if ext in {".xlsx", ".xls"}:
            try:
                markdown, sp_diags = parse_spreadsheet(path)
                diagnostics.extend(sp_diags)
                layout_mode = LayoutMode.STRUCTURED_MARKDOWN
            except Exception as exc:
                if strict:
                    raise
                diagnostics.append(
                    DiagnosticItem(
                        code="spreadsheet_parse_failed",
                        severity=ValidationSeverity.SOFT_WARNING,
                        stage=PipelineStage.PARSING.value,
                        message=f"工作表解析失败，已保留原件：{exc}",
                        target_path=str(path),
                        recoverable=True,
                        suggested_action=SuggestedAction.RETRY_ITEM.value,
                    )
                )
                markdown = ""
                layout_mode = LayoutMode.RETAINED_ONLY
            return self._finalize_office(path, ext, markdown, assets, diagnostics, layout_mode)

        # 2. Confluence / Word HTML / MHTML saved with `.doc` extension
        if ext == ".doc" and is_mhtml_or_html_doc(path):
            doc = parse_mhtml_or_html_doc(path, options=options)
            return self._finalize_office(
                path,
                ext,
                doc.markdown,
                list(doc.assets),
                list(doc.diagnostics),
                LayoutMode(doc.layout_mode),
                extra_meta=dict(doc.metadata),
                options=options,
            )

        # 3. Binary legacy `.doc` / `.ppt` — use local LibreOffice when installed
        if ext in {".doc", ".ppt"}:
            from ultrakb.parsing.libreoffice_provider import (
                LocalLibreOfficeParser,
                detect_libreoffice_binary,
            )

            if detect_libreoffice_binary() is not None:
                try:
                    return LocalLibreOfficeParser(pdf_parser=self).parse(path, options=options)
                except Exception as exc:
                    logger.warning("LibreOffice helper failed for %s: %s", path.name, exc)
                    if strict:
                        raise
                    diagnostics.append(
                        DiagnosticItem(
                            code="office_light_parse_fallback",
                            severity=ValidationSeverity.SOFT_WARNING,
                            stage=PipelineStage.PARSING.value,
                            message=(f"本机 LibreOffice 转换 {ext} 失败，已保留原件：{exc}"),
                            target_path=str(path),
                            recoverable=True,
                            suggested_action=SuggestedAction.CONFIGURE_PARSER.value,
                        )
                    )
                    return self._finalize_office(
                        path, ext, "", assets, diagnostics, LayoutMode.RETAINED_ONLY
                    )

        seen_media_hashes: dict[str, str] = {}
        if options.extract_assets and ext in {".docx", ".pptx"}:
            zip_assets, zip_diags = _extract_ooxml_media(
                path,
                output_dir=options.asset_output_dir,
                seen_hashes=seen_media_hashes,
            )
            assets.extend(zip_assets)
            diagnostics.extend(zip_diags)

        markdown = ""
        layout_mode = LayoutMode.STRUCTURED_MARKDOWN
        try:
            from markitdown import MarkItDown

            converter = MarkItDown()
            result = converter.convert(str(path), keep_data_uris=True)
            markdown = (result.text_content or "").strip()
            if ext == ".docx":
                markdown = _extract_docx_missing_textboxes(path, markdown)
            if options.extract_assets and markdown:
                markdown, uri_assets = _extract_markdown_data_uris(
                    markdown,
                    output_dir=options.asset_output_dir,
                    start_index=len(assets),
                    seen_hashes=seen_media_hashes,
                )
                assets.extend(uri_assets)
        except Exception as exc:
            if strict:
                raise
            diagnostics.append(
                DiagnosticItem(
                    code="office_light_parse_fallback",
                    severity=ValidationSeverity.SOFT_WARNING,
                    stage=PipelineStage.PARSING.value,
                    message=(
                        f"内置轻量解析未能提取 {ext} 正文，已保留原件；"
                        f"可启用本机 LibreOffice 或外部解析器：{exc}"
                    ),
                    target_path=str(path),
                    recoverable=True,
                    suggested_action=SuggestedAction.CONFIGURE_PARSER.value,
                )
            )
            layout_mode = LayoutMode.RETAINED_ONLY

        return self._finalize_office(
            path, ext, markdown, assets, diagnostics, layout_mode, options=options
        )

    def _finalize_office(
        self,
        path: Path,
        ext: str,
        markdown: str,
        assets: list[ExtractedAsset],
        diagnostics: list[DiagnosticItem],
        layout_mode: LayoutMode,
        *,
        extra_meta: dict[str, Any] | None = None,
        options: ParseOptions | None = None,
    ) -> ParsedDocument:
        from ultrakb.parsing.cleaner import clean_markdown_text

        clean_meta: dict[str, Any] = {}
        if markdown:
            markdown, clean_stats = clean_markdown_text(markdown)
            clean_meta["cleaning"] = clean_stats.to_dict()

        pages: tuple[ParsedPage, ...] = ()
        metadata: dict[str, Any] = {"source_extension": ext, **(extra_meta or {}), **clean_meta}
        if markdown and len(markdown) > LONG_MARKDOWN_CHUNK_THRESHOLD:
            pages, page_titles = build_logical_pages(markdown)
            if pages:
                metadata["page_titles"] = list(page_titles)
                metadata["page_count"] = len(pages)

        parsed = ParsedDocument(
            markdown=markdown,
            pages=pages,
            assets=tuple(assets),
            layout_mode=layout_mode,
            provider_id=self.capabilities.provider_id,
            diagnostics=tuple(diagnostics),
            metadata=metadata,
        )
        if options is not None and (options.enable_ocr or bool(options.extra.get("ocr_images"))):
            from ultrakb.parsing.image_ocr import annotate_document_images

            parsed = annotate_document_images(parsed)
        return parsed

    def _parse_html(self, path: Path, *, options: ParseOptions) -> ParsedDocument:
        strict = options.validation_mode is ValidationMode.STRICT
        html_text, diagnostics, encoding = _decode_bytes(path.read_bytes(), path, strict=strict)
        from bs4 import BeautifulSoup
        from markdownify import markdownify

        soup = BeautifulSoup(html_text, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        body_html = str(soup.body) if soup.body is not None else str(soup)
        markdown = markdownify(body_html, heading_style="ATX").strip()
        assets: list[ExtractedAsset] = []
        if options.extract_assets and markdown:
            markdown, assets = _extract_markdown_data_uris(
                markdown, output_dir=options.asset_output_dir
            )
        return ParsedDocument(
            markdown=markdown,
            pages=(),
            assets=tuple(assets),
            layout_mode=LayoutMode.STRUCTURED_MARKDOWN,
            provider_id=self.capabilities.provider_id,
            diagnostics=tuple(diagnostics),
            metadata={"encoding": encoding, "source_extension": path.suffix.lower()},
        )

    def _parse_text(self, path: Path, *, options: ParseOptions) -> ParsedDocument:
        strict = options.validation_mode is ValidationMode.STRICT
        text, diagnostics, encoding = _decode_bytes(path.read_bytes(), path, strict=strict)
        ext = path.suffix.lower()
        if ext == ".csv":
            markdown = _format_csv_markdown(text)
        else:
            markdown = text
        pages: tuple[ParsedPage, ...] = ()
        metadata: dict[str, Any] = {"encoding": encoding, "source_extension": ext}
        if ext in {".md", ".markdown"} and len(markdown) > LONG_MARKDOWN_CHUNK_THRESHOLD:
            pages, page_titles = build_logical_pages(markdown)
            if pages:
                metadata["page_titles"] = list(page_titles)
                metadata["page_count"] = len(pages)
        return ParsedDocument(
            markdown=markdown,
            pages=pages,
            assets=(),
            layout_mode=LayoutMode.STRUCTURED_MARKDOWN,
            provider_id=self.capabilities.provider_id,
            diagnostics=tuple(diagnostics),
            metadata=metadata,
        )


__all__ = [
    "BuiltinLightParser",
    "LOGICAL_CHUNK_MAX_CHARS",
    "LOGICAL_CHUNK_MIN_CHARS",
    "LONG_MARKDOWN_CHUNK_THRESHOLD",
    "build_logical_pages",
    "chunk_long_markdown",
]
