"""Isolate actual image pixels, leaving host prose/captions out of model input."""

import pymupdf

from ultrakb.images import _pdf_image_png

from .models import FigureInput


def isolate_figures(original, store, request_id, owner, settings, *, check_stop=lambda: None):
    figures = []
    with pymupdf.open(stream=original, filetype="pdf") as pdf:
        for number, page in enumerate(pdf, 1):
            check_stop()
            blocks = page.get_text("dict")["blocks"]
            images = [b for b in blocks if b["type"] == 1]
            drawings = page.get_drawings()
            for block in images:
                rect = pymupdf.Rect(block["bbox"])
                whole_page = rect.get_area() >= 0.8 * page.rect.get_area()
                # Whole-page pixels remain necessary body. Independent vision may
                # establish positive wordless evidence, even when OCR is off.
                if whole_page and (not settings.vision or page.get_text().strip()):
                    continue
                if block["width"] * block["height"] > settings.max_pixels:
                    continue
                if any(b["type"] == 0 and pymupdf.Rect(b["bbox"]).intersects(rect) for b in blocks):
                    continue  # Cannot isolate an overlaid native caption/text layer honestly.
                pixels = _pdf_image_png(block)
                if len(pixels) > settings.max_output_bytes:
                    continue
                asset = store.asset(request_id, pixels, "image/png", owner)
                figures.append(
                    FigureInput(
                        page=number,
                        ordinal=len([f for f in figures if f.page == number]),
                        image=asset,
                        bbox=tuple(float(v) for v in rect) if page.rotation == 0 else None,
                        entire_body=(
                            whole_page
                            and len(images) == 1
                            and not drawings
                            and page.first_annot is None
                            and (rect + (-1, -1, 1, 1)).contains(page.rect * page.derotation_matrix)
                        ),
                    )
                )
            if not images and drawings and not page.get_text().strip():
                rect = pymupdf.Rect(drawings[0]["rect"])
                for drawing in drawings[1:]:
                    rect |= drawing["rect"]
                rect = page.rect if page.rotation else (rect + (-3, -3, 3, 3)) & page.rect
                if rect.is_empty:
                    continue
                scale = min(1.5, (settings.max_pixels / rect.get_area()) ** 0.5)
                pixels = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=rect).tobytes(
                    "png"
                )
                asset = store.asset(request_id, pixels, "image/png", owner)
                figures.append(
                    FigureInput(
                        page=number,
                        ordinal=0,
                        image=asset,
                        bbox=tuple(float(v) for v in rect) if page.rotation == 0 else None,
                        entire_body=True,
                    )
                )
    return tuple(figures)
