"""Native parser for MHTML/HTML documents saved with `.doc` extension (Confluence exports)."""

from __future__ import annotations

import email
import hashlib
import mimetypes
from pathlib import Path
from urllib.parse import unquote

from ultrakb.locks import atomic_write_bytes
from ultrakb.parsing.contracts import ExtractedAsset, LayoutMode, ParsedDocument, ParseOptions
from ultrakb.validation_policy import DiagnosticItem

_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIP_MAGIC = b"PK\x03\x04"


def _sniff_image_media_type(payload: bytes) -> tuple[str, str] | None:
    """Detect embedded image type by file magic bytes even when MIME is octet-stream."""
    if payload.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if payload.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if payload.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", ".gif"
    if len(payload) >= 12 and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP":
        return "image/webp", ".webp"
    if payload.startswith(b"BM") and len(payload) >= 54:
        return "image/bmp", ".bmp"
    return None


def is_mhtml_or_html_doc(path: Path) -> bool:
    """Return True if a ``.doc`` file is actually MHTML or HTML text rather than binary OLE2."""
    try:
        head = path.read_bytes()[:2048]
    except OSError:
        return False
    if head.startswith(_OLE2_MAGIC) or head.startswith(_ZIP_MAGIC):
        return False
    lower = head.lstrip().lower()
    if lower.startswith((b"<!doctype html", b"<html", b"<head", b"<body", b"<?xml")):
        return True
    has_mime = b"mime-version:" in lower or b"content-type:" in lower
    has_multipart = b"multipart/related" in lower or b"text/html" in lower
    return has_mime and has_multipart


def _save_asset(
    asset_id: str,
    filename: str,
    media_type: str,
    raw: bytes,
    *,
    output_dir: Path | None,
) -> ExtractedAsset:
    digest = hashlib.sha256(raw).hexdigest()
    storage_path: Path | None = None
    data: bytes | None = raw
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        storage_path = output_dir / filename
        atomic_write_bytes(storage_path, raw)
        data = None
    return ExtractedAsset(
        asset_id=asset_id,
        filename=filename,
        media_type=media_type,
        sha256=digest,
        storage_path=storage_path,
        data=data,
    )


def _extract_mhtml_parts(
    raw: bytes,
    *,
    extract_assets: bool,
    output_dir: Path | None,
) -> tuple[str, list[ExtractedAsset], dict[str, str]]:
    msg = email.message_from_bytes(raw)
    html_parts: list[str] = []
    assets: list[ExtractedAsset] = []
    url_to_file: dict[str, str] = {}
    seen_hashes: dict[str, str] = {}
    img_counter = 0

    for part in msg.walk():
        ctype = (part.get_content_type() or "").lower()
        if ctype == "text/html":
            payload = part.get_payload(decode=True)
            if isinstance(payload, bytes):
                charset = part.get_content_charset() or "utf-8"
                try:
                    html_parts.append(payload.decode(charset, errors="replace"))
                except LookupError:
                    html_parts.append(payload.decode("utf-8", errors="replace"))
            continue

        if not extract_assets or part.is_multipart():
            continue

        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes) or len(payload) < 64:
            continue

        sniffed = _sniff_image_media_type(payload)
        if ctype.startswith("image/"):
            media_type = sniffed[0] if sniffed else ctype
            ext = sniffed[1] if sniffed else (mimetypes.guess_extension(ctype) or ".png")
        elif sniffed is not None:
            # Confluence MHTML commonly labels embedded PNG/JPEG parts as application/octet-stream.
            media_type, ext = sniffed
        else:
            continue

        if ext == ".jpe":
            ext = ".jpg"

        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_hashes:
            filename = seen_hashes[digest]
        else:
            img_counter += 1
            asset_id = f"mhtml_img_{img_counter:03d}"
            filename = f"{asset_id}{ext}"
            seen_hashes[digest] = filename
            assets.append(
                _save_asset(asset_id, filename, media_type, payload, output_dir=output_dir)
            )

        for key in (part.get("Content-Location"), part.get("Content-ID"), part.get_filename()):
            if not key:
                continue
            cleaned = str(key).strip().strip("<>")
            url_to_file[cleaned] = filename
            url_to_file[f"cid:{cleaned}"] = filename
            basename = Path(unquote(cleaned).replace("\\", "/")).name
            if basename:
                url_to_file[basename] = filename

    return "\n".join(html_parts), assets, url_to_file


def parse_mhtml_or_html_doc(path: Path, *, options: ParseOptions) -> ParsedDocument:
    """Parse an MHTML/HTML ``.doc`` export (such as Confluence) into structured Markdown."""
    raw = path.read_bytes()
    head = raw[:2048].lstrip().lower()
    assets: list[ExtractedAsset] = []
    url_to_file: dict[str, str] = {}
    diagnostics: list[DiagnosticItem] = []

    if b"mime-version:" in head or b"multipart/related" in head:
        html_text, assets, url_to_file = _extract_mhtml_parts(
            raw,
            extract_assets=options.extract_assets,
            output_dir=options.asset_output_dir,
        )
        fmt = "mhtml_doc"
    else:
        html_text = raw.decode("utf-8", errors="replace")
        fmt = "html_doc"

    from bs4 import BeautifulSoup
    from markdownify import markdownify

    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    if url_to_file:
        for img in soup.find_all("img"):
            src = img.get("src")
            if not isinstance(src, str) or not src.strip():
                continue
            cleaned = src.strip()
            mapped = (
                url_to_file.get(cleaned)
                or url_to_file.get(unquote(cleaned))
                or url_to_file.get(Path(unquote(cleaned).replace("\\", "/")).name)
            )
            if mapped:
                img["src"] = mapped

    body_html = str(soup.body) if soup.body is not None else str(soup)
    markdown = markdownify(body_html, heading_style="ATX").strip()

    return ParsedDocument(
        markdown=markdown,
        pages=(),
        assets=tuple(assets),
        layout_mode=LayoutMode.STRUCTURED_MARKDOWN,
        provider_id="builtin_light",
        diagnostics=tuple(diagnostics),
        metadata={"source_extension": path.suffix.lower(), "detected_format": fmt},
    )


__all__ = ["is_mhtml_or_html_doc", "parse_mhtml_or_html_doc"]
