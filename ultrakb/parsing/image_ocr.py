"""Optional in-image text indexing via local RapidOCR for diagrams and screenshots."""

from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import replace

import pymupdf

from ultrakb.parsing.contracts import ExtractedAsset, ParsedDocument

logger = logging.getLogger(__name__)

_MIN_OCR_IMAGE_DIM = 120
_MIN_OCR_MEANINGFUL_CHARS = 12
_MAX_OCR_CAPTION_CHARS = 600


def _read_asset_bytes(asset: ExtractedAsset) -> bytes | None:
    if asset.data is not None:
        return asset.data
    if asset.storage_path is not None and asset.storage_path.is_file():
        return asset.storage_path.read_bytes()
    return None


def _image_dimensions(asset: ExtractedAsset, raw: bytes) -> tuple[int, int] | None:
    if asset.width and asset.height:
        return asset.width, asset.height
    try:
        pix = pymupdf.Pixmap(raw)
        return pix.width, pix.height
    except Exception:
        return None


def _default_rapidocr_fn() -> Callable[[bytes], list[str]] | None:
    from ultrakb.parsing.local_engines import RapidOcrLocalParser

    parser = RapidOcrLocalParser()
    if parser._find_engine_module() is None:
        return None
    engine = parser._create_engine()
    return lambda raw: parser._extract_lines(engine(raw))


def _inject_caption(markdown: str, filename: str, caption: str) -> str:
    pattern = re.compile(r"(!\[[^\]]*\]\([^)]*" + re.escape(filename) + r"\))")
    block = f"\n\n> [图示文字] {caption}"

    def _repl(match: re.Match[str]) -> str:
        return match.group(1) + block

    return pattern.sub(_repl, markdown, count=1)


def annotate_document_images(
    doc: ParsedDocument,
    *,
    ocr_fn: Callable[[bytes], list[str]] | None = None,
    min_dim: int = _MIN_OCR_IMAGE_DIM,
    min_chars: int = _MIN_OCR_MEANINGFUL_CHARS,
) -> ParsedDocument:
    """Attach concise OCR text captions beneath content images (diagrams/screenshots)."""
    if not doc.assets:
        return doc

    runner = ocr_fn or _default_rapidocr_fn()
    if runner is None:
        return doc

    captions_by_sha: dict[str, str] = {}
    filename_captions: dict[str, str] = {}

    for asset in doc.assets:
        if not asset.media_type.startswith("image/"):
            continue
        if asset.sha256 and asset.sha256 in captions_by_sha:
            if captions_by_sha[asset.sha256]:
                filename_captions[asset.filename] = captions_by_sha[asset.sha256]
            continue

        raw = _read_asset_bytes(asset)
        if not raw:
            continue
        sha = asset.sha256 or hashlib.sha256(raw).hexdigest()
        if sha in captions_by_sha:
            if captions_by_sha[sha]:
                filename_captions[asset.filename] = captions_by_sha[sha]
            continue
        dims = _image_dimensions(asset, raw)
        if dims is not None and (dims[0] < min_dim or dims[1] < min_dim):
            captions_by_sha[sha] = ""
            continue
        try:
            lines = runner(raw)
        except Exception as exc:
            logger.debug("Image OCR skipped for %s: %s", asset.filename, exc)
            captions_by_sha[sha] = ""
            continue
        joined = " ".join(ln.strip() for ln in lines if ln.strip()).strip()
        meaningful = sum(unicodedata.category(c)[0] in {"L", "N"} for c in joined)
        if meaningful < min_chars:
            captions_by_sha[sha] = ""
            continue
        clipped = joined[:_MAX_OCR_CAPTION_CHARS]
        captions_by_sha[sha] = clipped
        filename_captions[asset.filename] = clipped

    if not filename_captions:
        return doc

    markdown = doc.markdown
    for filename, caption in filename_captions.items():
        markdown = _inject_caption(markdown, filename, caption)

    next_pages = tuple(
        replace(
            page,
            markdown=_apply_page_captions(page.markdown, filename_captions),
            text=_apply_page_captions(page.text, filename_captions),
        )
        for page in doc.pages
    )
    meta = {**dict(doc.metadata), "image_ocr_annotated": len(filename_captions)}
    return replace(doc, markdown=markdown, pages=next_pages, metadata=meta)


def _apply_page_captions(content: str, filename_captions: dict[str, str]) -> str:
    updated = content
    for filename, caption in filename_captions.items():
        if filename in updated:
            updated = _inject_caption(updated, filename, caption)
    return updated


__all__ = ["annotate_document_images"]
