"""Original-only PDF analysis. OCR never changes the document's classification."""

import unicodedata

import pymupdf

from ultrakb.import_text import assess_import_text

from .models import Evidence, PhysicalPage, RecognitionGap
from .policy import digest


def _native_body(page, minimum):
    """Require paragraph evidence; a title, running header or page number is insufficient."""
    page_body_lines = []
    page_top, page_bottom = None, None
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        body_lines = []
        for line in block["lines"]:
            middle = (line["bbox"][1] + line["bbox"][3]) / 2
            spans = [s for s in line["spans"] if s.get("alpha", 255) > 0 and s["size"] <= 24]
            text = "".join(s["text"] for s in spans)
            if (
                page.rect.height * 0.10 <= middle <= page.rect.height * 0.90
                and sum(unicodedata.category(c)[0] in {"L", "N"} for c in text) >= 4
            ):
                body_lines.append(text)
                page_body_lines.append(text)
                top, bottom = line["bbox"][1], line["bbox"][3]
                page_top = top if page_top is None else min(page_top, top)
                page_bottom = bottom if page_bottom is None else max(page_bottom, bottom)
        paragraph = "\n".join(body_lines)
        if (
            len(body_lines) >= 3
            and sum(unicodedata.category(c)[0] in {"L", "N"} for c in paragraph) >= max(80, minimum)
            and sum(c in ".!?。！？" for c in paragraph) >= 2
            and block["bbox"][3] - block["bbox"][1] >= page.rect.height * 0.12
        ):
            return True
    if page_top is not None and page_bottom is not None and len(page_body_lines) >= 5:
        combined = "\n".join(page_body_lines)
        if (
            sum(unicodedata.category(c)[0] in {"L", "N"} for c in combined) >= max(120, minimum * 2)
            and sum(c in ".!?。！？" for c in combined) >= 2
            and (page_bottom - page_top) >= page.rect.height * 0.18
        ):
            return True
    return False


def _visible_interior_chars(page) -> int:
    """Count visible alphanumeric/CJK characters inside the 10%-90% vertical body band."""
    total = 0
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            middle = (line["bbox"][1] + line["bbox"][3]) / 2
            if not (page.rect.height * 0.10 <= middle <= page.rect.height * 0.90):
                continue
            for span in line["spans"]:
                if span.get("alpha", 255) > 0:
                    total += sum(
                        unicodedata.category(c)[0] in {"L", "N"} for c in span.get("text", "")
                    )
    return total


def _extract_table_aware_text(page, fallback_text: str) -> str:
    """Preserve structured HTML ``<table>`` blocks when present, else keep raw page text."""
    try:
        from ultrakb.pdf_layout import native_pdf_blocks

        blocks = native_pdf_blocks(page)
    except Exception:
        return fallback_text
    if not any(block.get("source_role") == "table" for block in blocks):
        return fallback_text
    parts: list[str] = []
    for block in blocks:
        if block.get("type") != 0:
            continue
        lines = [
            "".join(str(span.get("text", "")) for span in line.get("spans", ()))
            for line in block.get("lines", ())
        ]
        rendered = "\n".join(ln for ln in lines if ln.strip()).strip()
        if rendered:
            parts.append(rendered)
    return "\n\n".join(parts) if parts else fallback_text


def analyze(original, store, request_id, settings, owner, *, check_stop=lambda: None):
    pages, evidence, gaps = [], [], []
    reliable_drafts: list[tuple[int, str]] = []
    native_body = False
    if len(original) > settings.max_bytes:
        raise ValueError("PDF exceeds the frozen input byte limit")
    with pymupdf.open(stream=original, filetype="pdf") as pdf:
        if not 0 < len(pdf) <= settings.max_pages or pdf.needs_pass:
            raise ValueError("PDF page limit exceeded, empty or encrypted")
        for ordinal, page in enumerate(pdf, 1):
            check_stop()
            text = page.get_text()
            meaningful = sum(unicodedata.category(c)[0] in {"L", "N"} for c in text)
            sentence = (
                meaningful >= 8
                and any(c in text for c in ".!?。！？")
                and (len(text.split()) >= 4 or any("\u3400" <= c <= "\u9fff" for c in text))
            )
            traces = page.get_texttrace()
            visible = any(span.get("type") != 3 and span.get("opacity", 1) > 0 for span in traces)
            images = page.get_image_info()
            large_image = any(
                pymupdf.Rect(info["bbox"]).get_area() >= page.rect.get_area() * 0.5
                for info in images
            )
            scale = min(1.5, (settings.max_pixels / (page.rect.width * page.rect.height)) ** 0.5)
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY)
            if pixmap.width * pixmap.height > settings.max_pixels:
                raise ValueError("PDF page exceeds the frozen pixel limit")
            quality = (meaningful >= settings.native_min_characters or sentence) and not (
                assess_import_text(text)
            )
            has_hidden = any(span.get("type") == 3 for span in traces)
            pixel_verified = False
            if quality and has_hidden:
                from .native_layer import verified_native_pixels

                pixel_verified = verified_native_pixels(page, pixmap, scale, traces)
                visible = pixel_verified
            elif quality and large_image and visible:
                from .native_layer import verified_native_pixels

                pixel_verified = verified_native_pixels(page, pixmap, scale, traces)
                if not pixel_verified:
                    # Slide decks and illustrated manuals draw visible vector text over full-bleed
                    # background graphics with zero hidden OCR spans. Require substantial visible
                    # interior text so scanned pages carrying only a header/footer stay gated.
                    visible = _visible_interior_chars(page) >= max(
                        24, settings.native_min_characters
                    )
            body = visible and _native_body(page, settings.native_min_characters)
            reliable = visible and quality
            native_body = native_body or (body and reliable)
            ink = sum(pixel < 240 for pixel in pixmap.samples) / (pixmap.width * pixmap.height)
            from .blank_page import verified_blank

            blank = (
                ink <= settings.blank_ink_fraction
                and not text.strip()
                and verified_blank(page, scale, images)
            )
            asset = store.asset(request_id, pixmap.tobytes("png"), "image/png", owner)
            pages.append(
                PhysicalPage(
                    page=ordinal,
                    width=float(page.rect.width),
                    height=float(page.rect.height),
                    rotation=page.rotation,
                    image=asset,
                    native_text=text,
                    native_reliable=reliable,
                    native_basis=("pixel_verified_layer" if pixel_verified else "visible_native")
                    if reliable
                    else None,
                    required_body=not blank,
                    no_body_basis="pixel_blank" if blank else None,
                    ink_fraction=ink,
                )
            )
            if reliable:
                reliable_drafts.append((ordinal, _extract_table_aware_text(page, text)))
            elif blank:
                gaps.append(
                    RecognitionGap(
                        page=ordinal,
                        status="not_required",
                        required=False,
                        reason=(
                            "Verified white pixels without lost original marks over the whole page"
                        ),
                        basis="pixel_blank",
                    )
                )
            else:
                gaps.append(
                    RecognitionGap(
                        page=ordinal,
                        status="not_attempted",
                        required=True,
                        reason="Necessary body recognition has not been attempted",
                    )
                )
    if reliable_drafts:
        from ultrakb.parsing.cleaner import clean_pages_markdown

        cleaned_pages, _ = clean_pages_markdown([raw for _, raw in reliable_drafts])
        for (ordinal, raw_text), cleaned in zip(reliable_drafts, cleaned_pages, strict=True):
            final_text = cleaned.strip() or raw_text.strip()
            evidence.append(
                Evidence(
                    evidence_id=digest([ordinal, "native_text", final_text]),
                    page=ordinal,
                    kind="native_text",
                    text=final_text,
                )
            )
    reliable_count = sum(1 for p in pages if p.native_reliable)
    reliable_chars = sum(
        sum(unicodedata.category(c)[0] in {"L", "N"} for c in p.native_text)
        for p in pages
        if p.native_reliable
    )
    slide_deck_native = (
        len(pages) >= 3 and reliable_count * 2 >= len(pages) and reliable_chars >= 200
    )
    classification = (
        "mixed_or_native"
        if native_body
        or slide_deck_native
        or (
            any(p.native_reliable for p in pages)
            and all(p.native_reliable or not p.required_body for p in pages)
        )
        else "unresolved"
        if any(p.native_text.strip() for p in pages)
        else "scan_only"
    )
    return tuple(pages), tuple(evidence), tuple(gaps), classification
