"""CNKI HN-format CAJ decoder (COMPRESSTEXT + TOC + embedded PDF reconstruction).

Pure-Python + pinned PyMuPDF decoder with zero external C++ shims or network
calls. Decodes CNKI ``HN`` files containing zlib-compressed ``COMPRESSTEXT``
page streams and optional TOC outlines into a clean, searchable multi-page PDF.
"""

from __future__ import annotations

import struct
import unicodedata
import zlib
from pathlib import Path

import pymupdf

_HN_PAGE_COUNT_OFFSET = 0x90
_HN_TOC_COUNT_OFFSET = 0x158
_HN_TOC_START_OFFSET = 0x15C
_HN_TOC_ENTRY_SIZE = 0x134
_HN_PAGE_ENTRY_SIZE = 20
_MAX_PAGES = 100_000
_MAX_TOC = 20_000

# CNKI HN Private Use Area layout control codepoints observed in COMPRESSTEXT streams.
_PUA_REPLACEMENTS: dict[str, str] = {
    "\ue5d2\ue5cf": "\n",  #  explicit CRLF
    "\ue5d2": "\n",  #  CR
    "\ue5cf": "\n",  #  LF
    "\ue5e5": " ",  #  space
    "\ue5ce": " ",  #  tab / wide space
    "\ue5e6": " ",
    "\ue5e7": " ",
}


def _normalize_hn_text(text: str) -> str:
    for src, dst in _PUA_REPLACEMENTS.items():
        text = text.replace(src, dst)
    # Strip any remaining PUA glyphs (U+E000..U+F8FF) that represent CNKI internal markers.
    cleaned_chars: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0xE000 <= code <= 0xF8FF:
            continue
        if code < 0x20 and ch not in {"\n", "\t"}:
            continue
        # Convert full-width ASCII digits/letters/punctuation to clean standard ASCII.
        if 0xFF01 <= code <= 0xFF5E:
            cleaned_chars.append(unicodedata.normalize("NFKC", ch))
        elif code == 0x3000:
            cleaned_chars.append(" ")
        else:
            cleaned_chars.append(ch)
    normalized = "".join(cleaned_chars)
    lines = [line.strip() for line in normalized.splitlines()]
    compact: list[str] = []
    for line in lines:
        if not line:
            if compact and compact[-1] != "":
                compact.append("")
        else:
            compact.append(line)
    from ultrakb.parsing.cleaner import clean_markdown_text

    cleaned, _ = clean_markdown_text("\n".join(compact).strip())
    return cleaned


def decode_hn_compresstext(raw: bytes) -> str:
    """Decode decompressed CNKI HN COMPRESSTEXT opcode stream into reading-order text."""
    pieces: list[str] = []
    i = 0
    n = len(raw)
    while i + 2 <= n:
        op = struct.unpack_from("<H", raw, i)[0]
        if op == 0x8001 and i + 8 <= n:
            _x, _y, b1, b2 = struct.unpack_from("<HHBB", raw, i + 2)
            if b2 >= 0x80:
                ch = bytes([b2, b1]).decode("gb18030", errors="replace")
            elif b2 == 0 and b1 > 0:
                ch = chr(b1)
            else:
                ch = bytes([b1, b2]).decode("gb18030", errors="replace")
            pieces.append(ch)
            i += 8
        elif op == 0x8000 and i + 6 <= n:
            i += 6
        elif op >= 0x8000 and i + 4 <= n:
            i += 4
        else:
            i += 2
    return _normalize_hn_text("".join(pieces))


def _parse_hn_toc(data: bytes, toc_num: int, page_num: int) -> list[list]:
    entries: list[list] = []
    for idx in range(toc_num):
        offset = _HN_TOC_START_OFFSET + idx * _HN_TOC_ENTRY_SIZE
        if offset + _HN_TOC_ENTRY_SIZE > len(data):
            break
        raw_entry = data[offset : offset + _HN_TOC_ENTRY_SIZE]
        title = raw_entry[:256].split(b"\x00", 1)[0].decode("gb18030", errors="replace").strip()
        if not title:
            continue
        page_str = raw_entry[256:280].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
        level = struct.unpack_from("<I", raw_entry, 304)[0]
        level = max(1, min(6, level if level > 0 else 1))
        try:
            page_idx = int(page_str)
        except ValueError:
            page_idx = 1
        page_idx = max(1, min(page_num, page_idx))
        entries.append([level, title, page_idx])
    # PyMuPDF requires the first TOC item to start at level 1 and never skip levels > +1.
    normalized: list[list] = []
    prev_level = 0
    for level, title, page_idx in entries:
        if prev_level == 0:
            lvl = 1
        else:
            lvl = min(level, prev_level + 1)
        normalized.append([lvl, title, page_idx])
        prev_level = lvl
    return normalized


def _extract_hn_page_jpeg(data: bytes, offset: int, limit: int) -> bytes | None:
    """Return embedded JFIF/JPEG bytes immediately following the page text block if present."""
    if offset + 16 > limit:
        return None
    img_type, _unknown, img_size = struct.unpack_from("<III", data, offset)
    if img_type != 2 or img_size <= 4 or offset + 12 + img_size > limit:
        return None
    payload = data[offset + 12 : offset + 12 + img_size]
    if payload.startswith(b"\xff\xd8"):
        return payload
    return None


def hn_to_pdf(data: bytes) -> tuple[bytes, int, list[str]]:
    """Decode a CNKI HN container into a clean searchable multi-page PDF via PyMuPDF."""
    if not data.startswith(b"HN") or len(data) < _HN_TOC_START_OFFSET + _HN_PAGE_ENTRY_SIZE:
        raise ValueError("Truncated or invalid HN CAJ header")

    page_num = struct.unpack_from("<I", data, _HN_PAGE_COUNT_OFFSET)[0]
    toc_num = struct.unpack_from("<I", data, _HN_TOC_COUNT_OFFSET)[0]
    if not 0 < page_num <= _MAX_PAGES or toc_num > _MAX_TOC:
        raise ValueError("Invalid HN CAJ header page or TOC counts")

    toc_end = _HN_TOC_START_OFFSET + _HN_TOC_ENTRY_SIZE * toc_num
    page_table_end = toc_end + _HN_PAGE_ENTRY_SIZE * page_num
    if page_table_end > len(data):
        raise ValueError("Truncated HN CAJ page directory")

    entries: list[tuple[int, int]] = []
    for idx in range(page_num):
        addr, text_size = struct.unpack_from("<II", data, toc_end + idx * _HN_PAGE_ENTRY_SIZE)
        if addr < page_table_end or addr + text_size > len(data):
            raise ValueError(f"Invalid HN CAJ page entry at page {idx + 1}")
        entries.append((addr, text_size))

    page_texts: list[str] = []
    page_jpegs: list[bytes | None] = []
    compresstext_pages = 0
    jpeg_pages = 0

    for idx, (addr, text_size) in enumerate(entries):
        next_addr = entries[idx + 1][0] if idx + 1 < len(entries) else len(data)
        chunk = data[addr : addr + text_size]
        marker = chunk.find(b"COMPRESSTEXT")
        page_text = ""
        if marker >= 0 and marker + 16 <= len(chunk):
            payload = chunk[marker + 16 :]
            decompressed: bytes | None = None
            for wbits in (15, -15):
                try:
                    decompressed = zlib.decompress(payload, wbits)
                    break
                except zlib.error:
                    continue
            if decompressed is not None:
                page_text = decode_hn_compresstext(decompressed)
                if page_text:
                    compresstext_pages += 1
        page_texts.append(page_text)

        jpeg = _extract_hn_page_jpeg(data, addr + text_size, next_addr)
        if jpeg is not None:
            jpeg_pages += 1
        page_jpegs.append(jpeg)

    if compresstext_pages == 0 and jpeg_pages == 0:
        raise ValueError("HN CAJ contains no decodable COMPRESSTEXT or JPEG page streams")

    toc = _parse_hn_toc(data, toc_num, page_num)
    with pymupdf.open() as pdf:
        for idx, (text, jpeg) in enumerate(zip(page_texts, page_jpegs, strict=True), start=1):
            page = pdf.new_page(width=595, height=842)
            if text:
                rect = pymupdf.Rect(42, 42, 553, 800)
                # Try decreasing font sizes so dense pages fit completely inside the 1:1 PDF page.
                inserted = -1.0
                for size in (10.5, 9.0, 7.5, 6.2, 5.0):
                    inserted = page.insert_textbox(
                        rect,
                        text,
                        fontsize=size,
                        fontname="china-s",
                        lineheight=1.25,
                    )
                    if inserted >= 0:
                        break
                    # Reset page before retrying with smaller font
                    page.clean_contents()
                    pdf.delete_page(idx - 1)
                    page = pdf.new_page(pno=idx - 1, width=595, height=842)
                if inserted < 0:
                    page.insert_textbox(
                        rect,
                        text,
                        fontsize=4.5,
                        fontname="china-s",
                        lineheight=1.15,
                    )
            elif jpeg is not None:
                page.insert_image(page.rect, stream=jpeg)
        if toc:
            pdf.set_toc(toc)
        pdf_bytes = pdf.tobytes(garbage=3, deflate=True, no_new_id=True)

    diagnostics = [
        (
            f"Decoded HN CAJ ({page_num} pages, {compresstext_pages} COMPRESSTEXT text pages, "
            f"{jpeg_pages} embedded JPEG pages, {len(toc)} TOC entries)."
        )
    ]
    return pdf_bytes, page_num, diagnostics


def inspect_hn_path(path: Path) -> tuple[bytes, int, list[str]]:
    return hn_to_pdf(path.read_bytes())


__all__ = ["decode_hn_compresstext", "hn_to_pdf", "inspect_hn_path"]
