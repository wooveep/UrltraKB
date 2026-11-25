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
_HEADING_1_2_RE = re.compile(r"^(#{1,2})\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")

LONG_MARKDOWN_CHUNK_THRESHOLD = 4000
LOGICAL_CHUNK_MIN_CHARS = 2500
LOGICAL_CHUNK_MAX_CHARS = 4000


def _split_markdown_blocks(markdown: str) -> list[tuple[bool, str, str]]:
    """Split Markdown into ``(is_h1_or_h2, heading_text, block_text)`` preserving code fences."""
    blocks: list[tuple[bool, str, str]] = []
    buf: list[str] = []
    fence_char = ""

    def _flush() -> None:
        if buf:
            text = "\n".join(buf).strip()
            buf.clear()
            if text:
                blocks.append((False, "", text))

    for line in markdown.splitlines():
        if fence_match := _FENCE_RE.match(line):
            marker = fence_match.group(1)[0]
            fence_char = "" if fence_char == marker else (fence_char or marker)
            buf.append(line)
            continue
        if not fence_char:
            if heading_match := _HEADING_1_2_RE.match(line):
                _flush()
                blocks.append((True, heading_match.group(2).strip(), line.strip()))
                continue
            if not line.strip():
                _flush()
                continue
        buf.append(line)
    _flush()
    return blocks


def _split_oversized_block(text: str, max_chars: int) -> list[str]:
    """Break a single block exceeding *max_chars* along line boundaries."""
    if len(text) <= max_chars:
        return [text]
    pieces: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in text.splitlines():
        if len(line) > max_chars:
            if current:
                pieces.append("\n".join(current).strip())
                current, current_len = [], 0
            pieces.extend(
                seg
                for start in range(0, len(line), max_chars)
                if (seg := line[start : start + max_chars].strip())
            )
            continue
        added = len(line) + (1 if current else 0)
        if current and current_len + added > max_chars:
            pieces.append("\n".join(current).strip())
            current, current_len = [line], len(line)
        else:
            current.append(line)
            current_len += added
    if current:
        pieces.append("\n".join(current).strip())
    return [piece for piece in pieces if piece]


def chunk_long_markdown(
    markdown: str,
    *,
    threshold: int = LONG_MARKDOWN_CHUNK_THRESHOLD,
    target_min: int = LOGICAL_CHUNK_MIN_CHARS,
    target_max: int = LOGICAL_CHUNK_MAX_CHARS,
) -> list[tuple[str, str]]:
    """Split long Markdown (> *threshold* chars) into ``(heading, chunk_content)`` segments."""
    stripped = markdown.strip()
    if len(stripped) <= threshold:
        return []
    chunks: list[tuple[str, str]] = []
    parts: list[str] = []
    length = 0
    active_heading = chunk_heading = ""

    def _emit() -> None:
        nonlocal length, chunk_heading
        if parts and (body := "\n\n".join(parts).strip()):
            chunks.append((chunk_heading or active_heading or f"Section {len(chunks) + 1}", body))
        parts.clear()
        length = 0
        chunk_heading = ""

    for is_heading, heading_text, block_text in _split_markdown_blocks(stripped):
        if is_heading:
            if parts and (length >= target_min or length + len(block_text) + 2 > target_max):
                _emit()
            active_heading = heading_text
            chunk_heading = chunk_heading or heading_text
            parts.append(block_text)
            length += len(block_text) + (2 if len(parts) > 1 else 0)
            continue
        for piece in _split_oversized_block(block_text, target_max):
            added = len(piece) + (2 if parts else 0)
            if parts and length + added > target_max:
                _emit()
            chunk_heading = chunk_heading or active_heading
            parts.append(piece)
            length += len(piece) + (2 if len(parts) > 1 else 0)
    _emit()
    return chunks


def build_logical_pages(
    markdown: str,
    *,
    threshold: int = LONG_MARKDOWN_CHUNK_THRESHOLD,
    target_min: int = LOGICAL_CHUNK_MIN_CHARS,
    target_max: int = LOGICAL_CHUNK_MAX_CHARS,
) -> tuple[tuple[ParsedPage, ...], tuple[str, ...]]:
    """Convert long Markdown into consecutive 1-based logical ``ParsedPage`` objects and titles."""
    chunks = chunk_long_markdown(
        markdown, threshold=threshold, target_min=target_min, target_max=target_max
    )
    if not chunks:
        return (), ()
    pages = tuple(
        ParsedPage(page_number=idx, markdown=body, text=body, has_images="![" in body)
        for idx, (_title, body) in enumerate(chunks, start=1)
    )
    return pages, tuple(title for title, _body in chunks)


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


def _extract_ooxml_media(
    source_path: Path,
    *,
    output_dir: Path | None,
) -> tuple[list[ExtractedAsset], list[DiagnosticItem]]:
    assets: list[ExtractedAsset] = []
    diagnostics: list[DiagnosticItem] = []
    if not zipfile.is_zipfile(source_path):
        return assets, diagnostics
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
                if not data:
                    continue
                counter += 1
                basename = Path(info.filename).name
                media_type = mimetypes.guess_type(basename)[0] or "application/octet-stream"
                asset_id = f"office_img_{counter:03d}"
                assets.append(
                    _persist_asset(
                        asset_id,
                        f"{asset_id}_{basename}",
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
) -> tuple[str, list[ExtractedAsset]]:
    assets: list[ExtractedAsset] = []
    counter = start_index

    def _replace(match: re.Match[str]) -> str:
        nonlocal counter
        alt, ext, b64 = match.group(1), match.group(2).lower(), match.group(3)
        try:
            data = base64.b64decode(b64, validate=True)
            if not data:
                return match.group(0)
        except Exception:
            return "[嵌入图片解码失败]"
        counter += 1
        ext_clean = {"svg+xml": "svg", "jpeg": "jpg"}.get(ext, ext)
        asset_id = f"img_{counter:03d}"
        filename = f"{asset_id}.{ext_clean}"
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
        diagnostics: list[DiagnosticItem] = []
        pages: list[ParsedPage] = []
        assets: list[ExtractedAsset] = []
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
                    raw_dict = page.get_text("dict")
                    blocks = raw_dict.get("blocks", [])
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
                                    img_counter += 1
                                    asset_id = f"p{page_num}_img{img_counter}"
                                    filename = f"{asset_id}.png"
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
        return ParsedDocument(
            markdown=markdown,
            pages=tuple(pages),
            assets=tuple(assets),
            layout_mode=layout_mode,
            provider_id=self.capabilities.provider_id,
            diagnostics=tuple(diagnostics),
            metadata={"page_count": len(pages), "source_extension": ".pdf"},
        )

    def _parse_office(self, path: Path, *, options: ParseOptions) -> ParsedDocument:
        diagnostics: list[DiagnosticItem] = []
        assets: list[ExtractedAsset] = []
        ext = path.suffix.lower()
        strict = options.validation_mode is ValidationMode.STRICT

        if options.extract_assets and ext in {".docx", ".pptx", ".xlsx"}:
            zip_assets, zip_diags = _extract_ooxml_media(path, output_dir=options.asset_output_dir)
            assets.extend(zip_assets)
            diagnostics.extend(zip_diags)

        markdown = ""
        layout_mode = LayoutMode.STRUCTURED_MARKDOWN
        try:
            from markitdown import MarkItDown

            converter = MarkItDown()
            result = converter.convert(str(path), keep_data_uris=True)
            markdown = (result.text_content or "").strip()
            if options.extract_assets and markdown:
                markdown, uri_assets = _extract_markdown_data_uris(
                    markdown,
                    output_dir=options.asset_output_dir,
                    start_index=len(assets),
                )
                assets.extend(uri_assets)
        except Exception as exc:
            if ext in {".xlsx", ".xls"}:
                markdown, fb_diags = self._fallback_spreadsheet(path, exc, strict=strict)
                diagnostics.extend(fb_diags)
                layout_mode = LayoutMode.FALLBACK_TEXT
            elif strict:
                raise
            else:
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

        pages: tuple[ParsedPage, ...] = ()
        metadata: dict[str, Any] = {"source_extension": ext}
        if markdown and len(markdown) > LONG_MARKDOWN_CHUNK_THRESHOLD:
            pages, page_titles = build_logical_pages(markdown)
            if pages:
                metadata["page_titles"] = list(page_titles)
                metadata["page_count"] = len(pages)

        return ParsedDocument(
            markdown=markdown,
            pages=pages,
            assets=tuple(assets),
            layout_mode=layout_mode,
            provider_id=self.capabilities.provider_id,
            diagnostics=tuple(diagnostics),
            metadata=metadata,
        )

    def _fallback_spreadsheet(
        self,
        path: Path,
        original_exc: Exception,
        *,
        strict: bool,
    ) -> tuple[str, list[DiagnosticItem]]:
        diagnostics: list[DiagnosticItem] = []
        ext = path.suffix.lower()
        sections: list[str] = []
        try:
            if ext == ".xlsx":
                import openpyxl

                wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
                try:
                    for name in wb.sheetnames:
                        ws = wb[name]
                        buf = io.StringIO()
                        writer = csv.writer(buf)
                        for row in ws.iter_rows(values_only=True):
                            writer.writerow(["" if cell is None else str(cell) for cell in row])
                        table = _format_csv_markdown(buf.getvalue())
                        if table:
                            sections.append(f"## {name}\n\n{table}")
                finally:
                    wb.close()
            else:
                import xlrd

                book = xlrd.open_workbook(str(path))
                for sheet in book.sheets():
                    buf = io.StringIO()
                    writer = csv.writer(buf)
                    for r in range(sheet.nrows):
                        writer.writerow([str(sheet.cell_value(r, c)) for c in range(sheet.ncols)])
                    table = _format_csv_markdown(buf.getvalue())
                    if table:
                        sections.append(f"## {sheet.name}\n\n{table}")
            diagnostics.append(
                DiagnosticItem(
                    code="spreadsheet_native_fallback",
                    severity=ValidationSeverity.AUTO_REPAIRED,
                    stage=PipelineStage.PARSING.value,
                    message=f"MarkItDown 解析表格失败，已自动回退原生工作表提取：{original_exc}",
                    target_path=str(path),
                    repair_action="openpyxl_xlrd_fallback",
                    recoverable=False,
                    suggested_action=SuggestedAction.NONE.value,
                )
            )
            return "\n\n".join(sections), diagnostics
        except Exception as fallback_exc:
            if strict:
                raise fallback_exc from original_exc
            diagnostics.append(
                DiagnosticItem(
                    code="spreadsheet_parse_failed",
                    severity=ValidationSeverity.SOFT_WARNING,
                    stage=PipelineStage.PARSING.value,
                    message=f"工作表解析失败，已跳过正文：{fallback_exc}",
                    target_path=str(path),
                    recoverable=True,
                    suggested_action=SuggestedAction.RETRY_ITEM.value,
                )
            )
            return "", diagnostics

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
    "LONG_MARKDOWN_CHUNK_THRESHOLD",
    "build_logical_pages",
    "chunk_long_markdown",
]
