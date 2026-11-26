"""Image extraction and copy utilities for the UltraKB converter pipeline."""

from __future__ import annotations

import base64
import logging
import math
import re
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote_to_bytes

import pymupdf

from ultrakb.locks import atomic_write_bytes
from ultrakb.markdown_images import apply_image_edits, image_references
from ultrakb.pdf_layout import native_pdf_blocks
from ultrakb.source_contract import NATIVE_PAGE_POLICY

if TYPE_CHECKING:
    from ultrakb.inputs import PreparedImage

logger = logging.getLogger(__name__)

# Matches: ![alt](data:image/ext;base64,DATA)
_BASE64_RE = re.compile(r"!\[([^\]]*)\]\(data:image/([^;]+);base64,([^)]+)\)")

# Matches: ![alt](relative/path) — excludes http(s):// and data: URIs
_RELATIVE_RE = re.compile(r"!\[([^\]]*)\]\((?!https?://|data:)([^)]+)\)")


# Minimum pixel dimension — skip icons, bullets, and tiny artifacts
_MIN_IMAGE_DIM = 32
_DECORATIVE_STRIP_MAX_SHORT_SIDE = 40
_DECORATIVE_STRIP_MIN_ASPECT = 12.0
_BLANK_BG_MIN_AREA = 200 * 200
_REPEATED_BOILERPLATE_MIN_PAGES = 5
_REPEATED_BOILERPLATE_RATIO = 0.3
PDF_IMAGE_POLICY = "pdf-block-soft-mask-margin-v2"


def _is_decorative_strip(width: int, height: int) -> bool:
    """Detect thin header/footer divider rules or color bands."""
    short_side = min(width, height)
    long_side = max(width, height)
    if short_side <= 0:
        return True
    return (
        short_side < _DECORATIVE_STRIP_MAX_SHORT_SIDE
        and (long_side / short_side) > _DECORATIVE_STRIP_MIN_ASPECT
    )


def _is_blank_background_pixmap(pix: pymupdf.Pixmap, *, page_count: int) -> bool:
    """Skip large pure-white or fully transparent master-page background rectangles."""
    if page_count < 2 or pix.width * pix.height < _BLANK_BG_MIN_AREA:
        return False
    samples = pix.samples
    channels = pix.n
    if not samples or channels <= 0:
        return False
    total_pixels = pix.width * pix.height
    step = max(1, total_pixels // 1024)
    has_alpha = bool(pix.alpha)
    color_channels = channels - 1 if has_alpha else channels
    for idx in range(0, total_pixels, step):
        offset = idx * channels
        if has_alpha and samples[offset + color_channels] <= 4:
            continue
        for c in range(color_channels):
            if samples[offset + c] < 252:
                return False
    return True


def _image_box(bbox) -> tuple[float, ...]:
    return tuple(round(coordinate, 4) for coordinate in bbox)


def _repeated_margin_images(doc: pymupdf.Document) -> dict[int, set[tuple[float, ...]]]:
    """Return repeated small image placements wholly within the header or footer."""
    total_pages = len(doc)
    if total_pages < _REPEATED_BOILERPLATE_MIN_PAGES:
        return {}
    counts: Counter[tuple[str, bytes]] = Counter()
    placements = {}
    for index, page in enumerate(doc):
        bounds = page.rect
        height = bounds.height * 0.1
        width = bounds.width * 0.45
        boxes: dict[tuple[float, ...], set[tuple[str, bytes]]] = {}
        # Image metadata also covers inline images without building a second
        # full text/image-block dictionary or retaining encoded image bodies.
        for image in page.get_image_info(hashes=True):
            box = pymupdf.Rect(image["bbox"]) * page.rotation_matrix
            if not (0 < box.height <= height and 0 < box.width <= width):
                continue
            band = (
                "header"
                if box.y1 <= bounds.y0 + height
                else "footer"
                if box.y0 >= bounds.y1 - height
                else None
            )
            if band is not None:
                boxes.setdefault(_image_box(box), set()).add((band, image["digest"]))
        counts.update({key for keys in boxes.values() for key in keys})
        placements[index] = boxes
    threshold = max(3, math.ceil(total_pages * _REPEATED_BOILERPLATE_RATIO))
    return {
        index: {box for box, keys in boxes.items() if all(counts[key] >= threshold for key in keys)}
        for index, boxes in placements.items()
    }


def _pdf_image_pixmap(block: dict) -> pymupdf.Pixmap:
    """Build an RGB(A) pixmap preserving any separately encoded opacity mask."""
    pix = pymupdf.Pixmap(block["image"])
    if pix.colorspace is not None and pix.colorspace.n > 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    if mask := block.get("mask"):
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
        pix = pymupdf.Pixmap(pix, pymupdf.Pixmap(mask))
    return pix


def _pdf_image_png(block: dict, *, page_count: int = 1) -> bytes | None:
    """Keep a PDF image's separately encoded opacity mask; return None for blank backgrounds."""
    pix = _pdf_image_pixmap(block)
    if _is_blank_background_pixmap(pix, page_count=page_count):
        return None
    return pix.tobytes("png")


def md_image_ref(alt: str, doc_name: str, filename: str) -> str:
    """Markdown image reference as written into ``wiki/sources/<doc>.md``.

    Note-relative (``images/{doc}/{file}``): source pages live directly in
    ``wiki/sources/``, so this resolves in every renderer that resolves links
    relative to the containing file (Obsidian, GitHub, VS Code). Internal
    metadata (the per-page JSON of long docs) keeps wiki-root-relative
    ``sources/images/...`` paths instead — those are consumed by tools that
    resolve against the wiki root, not rendered from a note.
    """
    return f"![{alt}](images/{doc_name}/{filename})"


def extract_pdf_images(pdf_path: Path, doc_name: str, images_dir: Path) -> dict[int, list[str]]:
    """Extract images from a PDF using pymupdf's dict-mode block iteration.

    Uses ``page.get_text("dict")`` to find image blocks (type 1) in reading
    order. Each image block is rendered via :class:`pymupdf.Pixmap` and saved
    as PNG. This captures both embedded bitmaps *and* vector-rendered figures
    that ``get_images()`` would miss.

    Returns a mapping of page_number (1-based) → list of image paths. Paths
    are wiki-root-relative (``sources/images/...``) — internal metadata for
    tools that resolve against the wiki root, not note-rendered markdown.
    """
    images_dir.mkdir(parents=True, exist_ok=True)
    page_images: dict[int, list[str]] = {}
    img_counter = 0

    with pymupdf.open(str(pdf_path)) as doc:
        page_count = len(doc)
        repeated_boxes = _repeated_margin_images(doc)
        skipped_noise = 0
        for page_idx in range(page_count):
            page = doc[page_idx]
            page_num = page_idx + 1
            margin_boxes = repeated_boxes.get(page_idx, set())

            for block in page.get_text("dict")["blocks"]:
                if block["type"] != 1:  # not an image block
                    continue

                width = int(block.get("width", 0) or 0)
                height = int(block.get("height", 0) or 0)
                if width < _MIN_IMAGE_DIM or height < _MIN_IMAGE_DIM:
                    continue
                if _is_decorative_strip(width, height):
                    skipped_noise += 1
                    continue

                image_bytes = block.get("image")
                if not image_bytes:
                    continue
                if (
                    margin_boxes
                    and _image_box(pymupdf.Rect(block["bbox"]) * page.rotation_matrix)
                    in margin_boxes
                ):
                    skipped_noise += 1
                    continue

                try:
                    image_png = _pdf_image_png(block, page_count=page_count)
                    if image_png is None:
                        skipped_noise += 1
                        continue
                    img_counter += 1
                    filename = f"p{page_num}_img{img_counter}.png"
                    save_path = images_dir / filename
                    atomic_write_bytes(save_path, image_png)
                except Exception:
                    logger.warning("Failed to save image block on page %d", page_num)
                    continue

                rel_path = f"sources/images/{doc_name}/{filename}"
                page_images.setdefault(page_num, []).append(rel_path)
        if skipped_noise:
            logger.info(
                "Filtered %d repeated/decorative PDF image blocks across %d pages of %s",
                skipped_noise,
                page_count,
                pdf_path.name,
            )
    return page_images


def convert_pdf_to_pages(
    pdf_path: Path, doc_name: str, images_dir: Path, *, allow_empty_text: bool = False
) -> list[dict]:
    """Convert a PDF to per-page dicts with text content and images.

    Each dict has ``{"page": int, "content": str, "images": [{"path": str}]}``.
    Images are saved to *images_dir* and referenced with wiki-root-relative
    ``sources/images/...`` paths — these pages land in ``sources/<doc>.json``
    (never rendered from a note), and both ``get_wiki_page_content`` and
    ``read_wiki_image`` resolve them against the wiki root.
    """
    from ultrakb.import_text import require_pdf_text

    require_pdf_text(pdf_path, allow_empty=allow_empty_text)
    images_dir.mkdir(parents=True, exist_ok=True)
    pages: list[dict] = []
    img_counter = 0

    with pymupdf.open(str(pdf_path)) as doc:
        page_count = len(doc)
        repeated_boxes = _repeated_margin_images(doc)
        skipped_noise = 0
        for page_idx in range(page_count):
            page = doc[page_idx]
            page_num = page_idx + 1
            margin_boxes = repeated_boxes.get(page_idx, set())
            parts: list[str] = []
            page_images: list[dict] = []
            reference_spans: list[list[int]] = []
            content_spans: list[dict] = []
            cursor = 0

            for block in native_pdf_blocks(page):
                if block["type"] == 0:  # text block
                    lines = []
                    for line in block["lines"]:
                        spans_text = "".join(span["text"] for span in line["spans"])
                        lines.append(spans_text)
                    part = "\n".join(lines)
                    if block.get("source_role") == "table":
                        content_spans.append(
                            {"role": "table", "span": [cursor, cursor + len(part)]}
                        )
                    parts.append(part)
                    cursor += len(part) + 1

                elif block["type"] == 1:  # image block
                    width = int(block.get("width", 0) or 0)
                    height = int(block.get("height", 0) or 0)
                    if width < _MIN_IMAGE_DIM or height < _MIN_IMAGE_DIM:
                        continue
                    if _is_decorative_strip(width, height):
                        skipped_noise += 1
                        continue
                    image_bytes = block.get("image")
                    if not image_bytes:
                        continue
                    if margin_boxes and _image_box(block["bbox"]) in margin_boxes:
                        skipped_noise += 1
                        continue
                    try:
                        image_png = _pdf_image_png(block, page_count=page_count)
                        if image_png is None:
                            skipped_noise += 1
                            continue
                        img_counter += 1
                        filename = f"p{page_num}_img{img_counter}.png"
                        atomic_write_bytes(images_dir / filename, image_png)
                        img_path = f"sources/images/{doc_name}/{filename}"
                        part = f"\n![image]({img_path})\n"
                        start = cursor + len("\n![image](")
                        reference_spans.append([start, start + len(img_path)])
                        content_spans.append(
                            {
                                "role": "image",
                                "span": [start, start + len(img_path)],
                                "generated_span": [cursor, cursor + len(part)],
                            }
                        )
                        parts.append(part)
                        cursor += len(part) + 1
                        page_images.append({"path": img_path})
                    except Exception:
                        logger.warning("Failed to save image block on page %d", page_num)

            pages.append(
                {
                    "page": page_num,
                    "content": "\n".join(parts),
                    "images": page_images,
                    "image_reference_spans": reference_spans,
                    "source_structure_policy": NATIVE_PAGE_POLICY,
                    "content_spans": content_spans,
                    "unit_kind": "page",
                    "printed_page_label": page.get_label() or None,
                }
            )
        if skipped_noise:
            logger.info(
                "Filtered %d repeated/decorative PDF image blocks across %d pages of %s",
                skipped_noise,
                page_count,
                pdf_path.name,
            )
    return pages


def convert_pdf_with_images(
    pdf_path: Path,
    doc_name: str,
    images_dir: Path,
    *,
    page_records: list[dict] | None = None,
    allow_empty_text: bool = False,
) -> str:
    """Convert a PDF to markdown with inline images using pymupdf dict-mode.

    Iterates blocks in reading order per page. Text blocks become text,
    image blocks are saved to disk and replaced with a note-relative
    ``![image](images/{doc_name}/...)`` link inline — preserving the
    original position in the document.

    Returns the full markdown string.
    """
    from ultrakb.source_contract import note_relative_pages

    pages = convert_pdf_to_pages(pdf_path, doc_name, images_dir, allow_empty_text=allow_empty_text)
    if page_records is not None:
        page_records.extend(pages)
    return "\n".join("\n\n\n" + page["content"] for page in note_relative_pages(pages))


def extract_base64_images(
    markdown: str,
    doc_name: str,
    images_dir: Path,
    *,
    edits: list[tuple[int, int, str]] | None = None,
    references=None,
    issues: list[str] | None = None,
) -> str:
    """Decode base64-embedded images, save to disk, and rewrite markdown links.

    For each ``![alt](data:image/ext;base64,DATA)`` match:
    - Decode base64 bytes → save to ``images_dir/img_NNN.ext``
    - Replace the link with ``![alt](images/{doc_name}/img_NNN.ext)``
    - On decode failure: retain an explicit asset gap, never send encoded data as text.
    """
    counter = 0
    replacements = []

    for reference in references if references is not None else image_references(markdown):
        data = re.fullmatch(r"data:image/([^;,]+)((?:;[^,]*)?),(.*)", reference.source, re.DOTALL)
        if data is None:
            continue
        alt, ext, parameters, payload = reference.alt, data.group(1), data.group(2), data.group(3)
        try:
            if not re.fullmatch(r"[a-zA-Z0-9.+-]+", ext):
                raise ValueError("Invalid data-image media type")
            image_bytes = (
                base64.b64decode(payload, validate=True)
                if "base64" in parameters.lower().split(";")
                else unquote_to_bytes(payload)
            )
            if not image_bytes:
                raise ValueError("Empty data image")
            from ultrakb.figure_assets import asset_path

            asset_path(image_bytes)
        except Exception:
            logger.warning(
                "Failed to decode base64 image (alt=%r, ext=%r); original retained separately.",
                alt,
                ext,
            )
            replacements.append(
                (
                    reference.start,
                    reference.end,
                    "about:invalid#original-image"
                    if reference.html
                    else "[原图未保存：内嵌图片数据无效；请查看保留原件]",
                )
            )
            if issues is not None:
                issues.append(f"Invalid embedded image at {reference.start}:{reference.end}")
            continue

        counter += 1
        ext = {"svg+xml": "svg", "x-icon": "ico"}.get(ext.lower(), ext)
        filename = f"img_{counter:03d}.{ext}"
        dest = images_dir / filename
        images_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(dest, image_bytes)

        new_ref = reference.relocated(f"images/{doc_name}/{filename}")
        replacements.append((reference.start, reference.end, new_ref))

    if edits is not None:
        edits.extend(replacements)
    return apply_image_edits(markdown, replacements)


def relative_image_paths(markdown: str, source_dir: Path, *, references=None) -> dict[str, Path]:
    """Resolve local image references contained by the original document directory."""
    root = source_dir.resolve()
    return {
        reference.source: path
        for reference in (references if references is not None else image_references(markdown))
        if reference.local_path is not None
        and (path := (root / reference.local_path).resolve()).is_relative_to(root)
    }


def copy_relative_images(
    markdown: str,
    source_dir: Path,
    doc_name: str,
    images_dir: Path,
    *,
    prepared: dict[str, PreparedImage] | None = None,
    edits: list[tuple[int, int, str]] | None = None,
    references=None,
    issues: list[str] | None = None,
) -> str:
    """Copy locally-referenced images into the KB images directory and rewrite links.

    For each ``![alt](relative/path)`` match (skipping http/https and data URIs):
    - Resolve path relative to ``source_dir``
    - Copy to ``images_dir/{filename}``
    - Replace link with ``![alt](images/{doc_name}/{filename})``
    - Missing source file: log a warning and leave the original text unchanged.
    """
    replacements = []
    # Track the destination chosen for each already-copied source so the same
    # image referenced twice isn't duplicated, plus the set of taken names so
    # two *different* sources that share a basename (e.g. ``a/logo.png`` and
    # ``b/logo.png``) don't overwrite each other and collapse both links onto a
    # single image.
    assigned: dict[Path, str] = {}
    taken: set[str] = {path.name for path in images_dir.iterdir()} if images_dir.exists() else set()
    paths = (
        relative_image_paths(markdown, source_dir, references=references)
        if prepared is None
        else {reference: image.original for reference, image in prepared.items()}
    )

    for reference in references if references is not None else image_references(markdown):
        if reference.local_path is None:
            continue
        rel_path = reference.source
        src = paths.get(rel_path)
        frozen = prepared[rel_path].path if prepared is not None and src is not None else src
        if issues is not None:
            try:
                from ultrakb.figure_assets import asset_path

                if frozen is None or not frozen.is_file():
                    raise ValueError("Original image was not acquired")
                asset_path(frozen.read_bytes())
            except (OSError, ValueError) as error:
                issues.append(f"Image not retained: {rel_path[:160]} ({type(error).__name__})")
                replacements.append(
                    (
                        reference.start,
                        reference.end,
                        "about:invalid#original-image"
                        if reference.html
                        else "[原图未保存：来源图片缺失或损坏；请查看保留原件]",
                    )
                )
                continue
        if src is None:
            logger.warning("Image path escapes source dir: %s; skipping.", rel_path)
            continue
        if frozen is None or not frozen.is_file():
            logger.warning("Relative image not found: %s; leaving original link.", src)
            continue

        filename = assigned.get(src)
        if filename is None:
            filename = src.name
            n = 1
            while filename in taken:
                filename = f"{src.stem}_{n}{src.suffix}"
                n += 1
            assigned[src] = filename
            taken.add(filename)
            images_dir.mkdir(parents=True, exist_ok=True)
            from ultrakb.inputs import copy_stable

            copy_stable(frozen, images_dir / filename)

        new_ref = reference.relocated(f"images/{doc_name}/{filename}")
        replacements.append((reference.start, reference.end, new_ref))

    if edits is not None:
        edits.extend(replacements)
    return apply_image_edits(markdown, replacements)
