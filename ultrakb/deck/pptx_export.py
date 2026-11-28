"""Reflow a retained HTML Deck into editable PowerPoint slides."""

from __future__ import annotations

from base64 import b64decode
from dataclasses import dataclass
from io import BytesIO

from bs4 import BeautifulSoup, NavigableString, Tag
from PIL.Image import DecompressionBombError
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_AUTO_SIZE
from pptx.parts.image import Image
from pptx.slide import Slide
from pptx.util import Inches, Pt

PPTX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
_SLIDE_WIDTH = 40 / 3
_MARGIN = 0.75
_TEXT_BLOCKS = ("section", "div", "p", "blockquote", "li", "pre", "h1", "h2", "h3", "h4", "text")
_HEADINGS = {"h1", "h2", "h3", "h4"}


@dataclass(frozen=True)
class _Picture:
    data: bytes
    size: tuple[int, int]


@dataclass(frozen=True)
class _Table:
    rows: list[list[str]]


def _picture(tag: Tag) -> _Picture | None:
    src = str(tag.get("src", ""))
    kind, sep, data = src.partition(",")
    if not sep or kind not in {
        "data:image/png;base64",
        "data:image/jpeg;base64",
        "data:image/gif;base64",
    }:
        return None
    try:
        image = Image.from_blob(b64decode("".join(data.split()), validate=True))
        width, height = image.size
        if image.ext not in {"png", "jpg", "gif"}:
            return None
    except (ValueError, OSError, DecompressionBombError):
        return None
    if width <= 0 or height <= 0:
        return None
    return _Picture(image.blob, (width, height))


def _text_lines(section: Tag) -> list[tuple[str, str]]:
    lines: list[tuple[str, str]] = []
    current = section
    parts: list[str] = []

    def flush() -> None:
        text = " ".join("".join(parts).split())
        if text:
            lines.append((current.name, text))
        parts.clear()

    for item in section.descendants:
        if isinstance(item, Tag) and item.name == "br":
            flush()
        elif type(item) is NavigableString:
            owner = item.find_parent(_TEXT_BLOCKS) or section
            if owner is not current:
                flush()
                current = owner
            parts.append(str(item))
    flush()
    return lines


def _slide_content(section: Tag) -> tuple[str, list[tuple[str, str]], list[_Picture | _Table]]:
    for hidden in section.select("script, style, template, button, [hidden], [aria-hidden='true']"):
        hidden.decompose()

    visuals: list[_Picture | _Table] = []
    for element in section.select("table, img"):
        # A table owns its rows and inline cells.
        if element.find_parent("table") is not None:
            continue
        if element.name == "table":
            rows = [
                [
                    cell.get_text(" ", strip=True)
                    for cell in row.find_all(("td", "th"), recursive=False)
                ]
                for row in element.find_all("tr")
            ]
            if rows := [row for row in rows if row]:
                visuals.append(_Table(rows))
            element.extract()
        elif picture := _picture(element):
            visuals.append(picture)
            element.extract()
        else:
            element.replace_with(str(element.get("alt", "")))

    title_node = section.find(("h1", "h2", "h3"))
    title = title_node.get_text(" ", strip=True) if isinstance(title_node, Tag) else ""
    if title and isinstance(title_node, Tag):
        title_node.extract()
    return title, _text_lines(section), visuals


def _draw_text(
    slide: Slide,
    lines: list[tuple[str, str]],
    left: float,
    top: float,
    width: float,
    height: float,
    *,
    title: bool = False,
) -> None:
    frame = slide.shapes.add_textbox(
        Inches(left), Inches(top), Inches(width), Inches(height)
    ).text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    for index, (tag, text) in enumerate(lines):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.text = f"•  {text}" if tag == "li" else text
        paragraph.font.size = Pt(32 if title else 19)
        paragraph.font.bold = title or tag in _HEADINGS
        paragraph.font.color.rgb = RGBColor.from_string("1D4ED8" if title else "1E293B")
        if not title:
            paragraph.space_after = Pt(8)


def _draw_visual(
    slide: Slide, visual: _Picture | _Table, left: float, top: float, width: float, height: float
) -> None:
    if isinstance(visual, _Picture):
        pixels_wide, pixels_high = visual.size
        scale = min(width / pixels_wide, height / pixels_high)
        picture_width, picture_height = pixels_wide * scale, pixels_high * scale
        slide.shapes.add_picture(
            BytesIO(visual.data),
            Inches(left + (width - picture_width) / 2),
            Inches(top + (height - picture_height) / 2),
            Inches(picture_width),
            Inches(picture_height),
        )
        return

    table = slide.shapes.add_table(
        len(visual.rows),
        max(len(row) for row in visual.rows),
        Inches(left),
        Inches(top),
        Inches(width),
        Inches(height),
    ).table
    for i, row in enumerate(visual.rows):
        for j, value in enumerate(row):
            frame = table.cell(i, j).text_frame
            frame.word_wrap = True
            frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
            frame.text = value
            frame.paragraphs[0].font.size = Pt(14)


def render_deck_pptx(html: str, name: str) -> bytes:
    """Export each stored slide without executing its HTML, scripts or remote links."""
    sections = BeautifulSoup(html, "html.parser").select("section.slide")
    if not sections:
        raise ValueError("此 Deck 没有可导出为 PPTX 的幻灯片。")
    deck = Presentation()
    deck.slide_width = Inches(_SLIDE_WIDTH)
    deck.slide_height = Inches(7.5)
    deck.core_properties.title = name
    width = _SLIDE_WIDTH - 2 * _MARGIN
    for section in sections:
        title, lines, visuals = _slide_content(section)
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        top = 0.6
        if title:
            _draw_text(slide, [("h1", title)], _MARGIN, top, width, 1.0, title=True)
            top = 1.75
        height = 7.5 - _MARGIN - top
        text_width = width * 0.57 if visuals else width
        if lines:
            _draw_text(slide, lines, _MARGIN, top, text_width, height)
        if visuals:
            offset = text_width + 0.3 if lines else 0.0
            row_height = height / len(visuals)
            for index, visual in enumerate(visuals):
                _draw_visual(
                    slide,
                    visual,
                    _MARGIN + offset,
                    top + index * row_height,
                    width - offset,
                    row_height * 0.94,
                )

    stream = BytesIO()
    deck.save(stream)
    return stream.getvalue()
