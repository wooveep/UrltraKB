"""Conservative original-pixel proof for hidden text in supported native fonts."""

import math

import pymupdf
from PIL import Image, ImageChops


def verified_native_pixels(page, pixmap, scale, traces):
    """Unknown fonts, transforms or mismatched glyphs require OCR instead of guessing."""
    if page.rotation or page.cropbox.x0 or page.cropbox.y0:
        return False
    aliases = {"Heiti": "china-s", "Song": "china-ss"}
    with pymupdf.open() as proof:
        target = proof.new_page(width=page.rect.width, height=page.rect.height)
        boxes = []
        for span in traces:
            font = aliases.get(span["font"], span["font"])
            if font not in {*pymupdf.Base14_fontnames, *aliases.values()} or span["dir"] != (1, 0):
                return False
            for code, _, origin, box in span["chars"]:
                character = chr(code)
                target.insert_text(origin, character, fontsize=span["size"], fontname=font)
                if not character.isspace():
                    boxes.append(box)
        if len(boxes) < 8:
            return False
        rendered = target.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY)
        if (rendered.width, rendered.height) != (pixmap.width, pixmap.height):
            return False
        original, expected = (
            Image.frombytes("L", (p.width, p.height), p.samples).point(
                lambda value: 255 if value < 200 else 0
            )
            for p in (pixmap, rendered)
        )
        union = ImageChops.lighter(original, expected).histogram()[255]
        intersection = ImageChops.darker(original, expected).histogram()[255]
        if not union or intersection / union < 0.98:
            return False
        for box in boxes:
            region = (
                math.floor(box[0] * scale),
                math.floor(box[1] * scale),
                math.ceil(box[2] * scale),
                math.ceil(box[3] * scale),
            )
            left, right = original.crop(region), expected.crop(region)
            union = ImageChops.lighter(left, right).histogram()[255]
            intersection = ImageChops.darker(left, right).histogram()[255]
            if not union or intersection / union < 0.98:
                return False
        return True
