"""OOXML .docx template inspection, rendering, and HTML preview."""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from html import escape as html_escape
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote, urlsplit

from lxml import etree

from ultrakb.skill import validate_skill_name

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{W_NS}}}"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

BUILTIN_TEMPLATE_ID = "builtin-report"
MAX_TEMPLATE_BYTES = 20 * 1024 * 1024  # 20 MB
MAX_TEMPLATE_EXPANDED_BYTES = 64 * 1024 * 1024

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_\-\u4e00-\u9fff]+)\s*\}\}")

_SAFE_XML_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)
_CONTENT_TYPE = "{http://schemas.openxmlformats.org/package/2006/content-types}"
_RELATIONSHIP = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_OFFICE_DOCUMENT = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)
_DOCX_MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
_RELS_TYPE = "application/vnd.openxmlformats-package.relationships+xml"
_WORD_DOCUMENT = "word/document.xml"

_CONTENT_TYPES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
    '  <Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
    '  <Default Extension="xml" ContentType="application/xml"/>\n'
    '  <Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.'
    'wordprocessingml.document.main+xml"/>\n'
    '  <Override PartName="/word/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.'
    'wordprocessingml.styles+xml"/>\n'
    "</Types>"
)

_ROOT_RELS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
    '  <Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/>\n'
    "</Relationships>"
)

_DOC_RELS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
    '  <Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
    'Target="styles.xml"/>\n'
    "</Relationships>"
)

_BUILTIN_STYLES_XML = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W_NS}">
  <w:docDefaults>
    <w:rPrDefault>
      <w:rPr>
        <w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Microsoft YaHei"/>
        <w:sz w:val="22"/>
        <w:szCs w:val="22"/>
        <w:color w:val="1E293B"/>
      </w:rPr>
    </w:rPrDefault>
    <w:pPrDefault>
      <w:pPr>
        <w:spacing w:after="140" w:line="320" w:lineRule="auto"/>
      </w:pPr>
    </w:pPrDefault>
  </w:docDefaults>
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
    <w:name w:val="Normal"/>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Title">
    <w:name w:val="Title"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr><w:spacing w:before="120" w:after="180"/></w:pPr>
    <w:rPr><w:b/><w:sz w:val="44"/><w:color w:val="0F172A"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Subtitle">
    <w:name w:val="Subtitle"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr><w:spacing w:after="240"/></w:pPr>
    <w:rPr><w:sz w:val="24"/><w:color w:val="475569"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading1">
    <w:name w:val="heading 1"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr><w:spacing w:before="280" w:after="140"/><w:outlineLvl w:val="0"/></w:pPr>
    <w:rPr><w:b/><w:sz w:val="32"/><w:color w:val="1D4ED8"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading2">
    <w:name w:val="heading 2"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr><w:spacing w:before="220" w:after="100"/><w:outlineLvl w:val="1"/></w:pPr>
    <w:rPr><w:b/><w:sz w:val="26"/><w:color w:val="0F172A"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading3">
    <w:name w:val="heading 3"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr><w:spacing w:before="160" w:after="80"/><w:outlineLvl w:val="2"/></w:pPr>
    <w:rPr><w:b/><w:sz w:val="23"/><w:color w:val="334155"/></w:rPr>
  </w:style>
</w:styles>"""

_BUILTIN_DOCUMENT_XML = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="{W_NS}">
  <w:body>
    <w:p>
      <w:pPr><w:pStyle w:val="Title"/></w:pPr>
      <w:r><w:t>专题分析报告</w:t></w:r>
    </w:p>
    <w:sectPr>
      <w:pgSz w:w="11906" w:h="16838"/>
      <w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/>
    </w:sectPr>
  </w:body>
</w:document>"""


def build_builtin_template_bytes() -> bytes:
    """Create a valid built-in Chinese/bilingual A4 Word report template."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES_XML)
        zf.writestr("_rels/.rels", _ROOT_RELS_XML)
        zf.writestr("word/_rels/document.xml.rels", _DOC_RELS_XML)
        zf.writestr("word/styles.xml", _BUILTIN_STYLES_XML)
        zf.writestr("word/document.xml", _BUILTIN_DOCUMENT_XML)
    return buf.getvalue()


def _parse_xml(data: bytes) -> etree._Element:
    try:
        return etree.fromstring(data, parser=_SAFE_XML_PARSER)
    except etree.XMLSyntaxError as exc:
        raise ValueError("无效的 .docx 文档：XML 无法解析") from exc


@contextmanager
def _bounded_docx(docx_bytes: bytes) -> Iterator[zipfile.ZipFile]:
    try:
        with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as archive:
            members = archive.infolist()
            if len({member.filename.casefold() for member in members}) != len(members):
                raise ValueError("Word 文档包含重复的包部件")
            if any(member.flag_bits & 1 for member in members):
                raise ValueError("Word 模板包不能加密")
            if any(
                member.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
                for member in members
            ):
                raise ValueError("Word 文档须使用 ZIP 存储或 Deflate 压缩")
            expanded = sum(member.file_size for member in members)
            if expanded > MAX_TEMPLATE_EXPANDED_BYTES:
                raise ValueError("Word 文档解包后超过 64 MiB 限制")
            yield archive
    except zipfile.BadZipFile as exc:
        raise ValueError("上传文件不是有效的 .docx 文档") from exc


def _read_docx_member(archive: zipfile.ZipFile, member: str | zipfile.ZipInfo) -> bytes:
    """Read a member of a size-checked archive in bounded chunks."""
    data = bytearray()
    with archive.open(member) as source:
        while chunk := source.read(64 * 1024):
            data.extend(chunk)
    return bytes(data)


def _verify_word_package(archive: zipfile.ZipFile) -> None:
    try:
        types = _parse_xml(_read_docx_member(archive, "[Content_Types].xml"))
        relationships = _parse_xml(_read_docx_member(archive, "_rels/.rels"))
    except KeyError as exc:
        raise ValueError(f"无效的 .docx 模板：缺少包部件 {exc.args[0]}") from exc
    if types.tag != f"{_CONTENT_TYPE}Types" or relationships.tag != f"{_RELATIONSHIP}Relationships":
        raise ValueError("无效的 .docx 模板：包类型或根关系 XML 无效")

    targets = [
        rel
        for rel in relationships.findall(f"{_RELATIONSHIP}Relationship")
        if rel.get("Type") == _OFFICE_DOCUMENT
    ]
    if len(targets) != 1 or targets[0].get("TargetMode", "Internal") != "Internal":
        raise ValueError("无效的 .docx 模板：正文须有唯一的包内根关系")
    target = targets[0].get("Target", "")
    url = urlsplit(target)
    if (
        url.scheme
        or url.netloc
        or "?" in target
        or "#" in target
        or "\\" in target
        or PurePosixPath(unquote(url.path).lstrip("/")).as_posix() != _WORD_DOCUMENT
    ):
        raise ValueError("无效的 .docx 模板：正文关系须指向 word/document.xml")

    for path, expected in ((_WORD_DOCUMENT, _DOCX_MAIN), ("_rels/.rels", _RELS_TYPE)):
        overrides = [
            item.get("ContentType")
            for item in types.findall(f"{_CONTENT_TYPE}Override")
            if item.get("PartName", "").casefold() == f"/{path}".casefold()
        ]
        extension = path.rsplit(".", 1)[1]
        defaults = [
            item.get("ContentType")
            for item in types.findall(f"{_CONTENT_TYPE}Default")
            if item.get("Extension", "").casefold() == extension
        ]
        declared = overrides or defaults
        if len(declared) != 1 or (declared[0] or "").casefold() != expected:
            raise ValueError(f"无效的 .docx 模板：{path} 的内容类型无效")


def _read_word_document(archive: zipfile.ZipFile) -> tuple[etree._Element, etree._Element]:
    _verify_word_package(archive)
    try:
        root = _parse_xml(_read_docx_member(archive, _WORD_DOCUMENT))
    except KeyError as exc:
        raise ValueError("无效的 .docx 模板：缺少 word/document.xml") from exc
    body = root.find(f"{W}body")
    if root.tag != f"{W}document" or body is None:
        raise ValueError("无效的 .docx 模板：缺少有效的 Word 正文")
    return root, body


def _paragraph_text(p: etree._Element) -> str:
    return "".join(t.text or "" for t in p.findall(f".//{W}t"))


def _resolve_style_map(styles_xml: bytes | None) -> dict[str, str]:
    """Map logical roles (title, subtitle, h1, h2, h3, normal) to template styleIds."""
    defaults = {
        "title": "Title",
        "subtitle": "Subtitle",
        "h1": "Heading1",
        "h2": "Heading2",
        "h3": "Heading3",
        "normal": "Normal",
    }
    if not styles_xml:
        return defaults
    try:
        root = _parse_xml(styles_xml)
    except etree.XMLSyntaxError:
        return defaults

    found: dict[str, str] = {}
    for style in root.findall(f"{W}style"):
        if style.get(f"{W}type") != "paragraph":
            continue
        style_id = style.get(f"{W}styleId") or ""
        name_el = style.find(f"{W}name")
        name_val = (name_el.get(f"{W}val") if name_el is not None else "") or ""
        low_id = style_id.lower().replace(" ", "")
        low_name = name_val.lower().replace(" ", "")
        if "title" == low_name or low_id == "title" or name_val == "标题":
            found.setdefault("title", style_id)
        elif "subtitle" == low_name or low_id == "subtitle" or name_val == "副标题":
            found.setdefault("subtitle", style_id)
        elif low_name in {"heading1", "标题1"} or low_id in {"heading1", "1"}:
            found.setdefault("h1", style_id)
        elif low_name in {"heading2", "标题2"} or low_id in {"heading2", "2"}:
            found.setdefault("h2", style_id)
        elif low_name in {"heading3", "标题3"} or low_id in {"heading3", "3"}:
            found.setdefault("h3", style_id)
        elif low_name in {"normal", "正文"} or low_id == "normal":
            found.setdefault("normal", style_id)
    return {**defaults, **found}


def inspect_docx_template(docx_bytes: bytes) -> dict[str, Any]:
    """Validate a .docx archive and extract placeholders, outline headings, and styles."""
    if len(docx_bytes) > MAX_TEMPLATE_BYTES:
        raise ValueError("模板文件超过 20 MB 限制")
    with _bounded_docx(docx_bytes) as zf:
        names = set(zf.namelist())
        doc_root, body = _read_word_document(zf)
        styles_xml = (
            _read_docx_member(zf, "word/styles.xml") if "word/styles.xml" in names else None
        )
        style_map = _resolve_style_map(styles_xml)

        placeholders: list[str] = []
        seen_ph: set[str] = set()
        xml_parts = ["word/document.xml"] + sorted(
            n for n in names if re.fullmatch(r"word/(?:header|footer)\d*\.xml", n)
        )
        for part in xml_parts:
            part_root = (
                doc_root if part == "word/document.xml" else _parse_xml(_read_docx_member(zf, part))
            )
            for p in part_root.findall(f".//{W}p"):
                txt = _paragraph_text(p)
                for match in _PLACEHOLDER_RE.finditer(txt):
                    key = match.group(1)
                    if key not in seen_ph:
                        seen_ph.add(key)
                        placeholders.append(key)

        heading_ids = {style_map["h1"], style_map["h2"], style_map["h3"], "1", "2", "3"}
        headings: list[str] = []
        for p in body.findall(f"{W}p"):
            ppr = p.find(f"{W}pPr")
            pstyle = ppr.find(f"{W}pStyle") if ppr is not None else None
            style_val = pstyle.get(f"{W}val") if pstyle is not None else ""
            outline = ppr.find(f"{W}outlineLvl") if ppr is not None else None
            is_heading = (
                style_val in heading_ids
                or (style_val or "").lower().startswith(("heading", "标题"))
                or outline is not None
            )
            if is_heading:
                text = _paragraph_text(p).strip()
                if text and not _PLACEHOLDER_RE.fullmatch(text):
                    headings.append(text)

        table_count = len(doc_root.findall(f".//{W}tbl"))

    return {
        "placeholders": placeholders,
        "headings": headings[:30],
        "table_count": table_count,
        "style_map": style_map,
        "mode": "placeholder" if placeholders else "style_outline",
    }


def _replace_placeholders_in_xml(root: etree._Element, values: dict[str, str]) -> int:
    """Replace {{key}} tokens in paragraphs while preserving the first run's formatting."""
    replaced = 0
    for p in root.findall(f".//{W}p"):
        full = _paragraph_text(p)
        if "{{" not in full:
            continue
        new_text = _PLACEHOLDER_RE.sub(lambda m: values.get(m.group(1), m.group(0)), full)
        if new_text == full:
            continue
        replaced += 1
        runs = p.findall(f"{W}r")
        first_rpr = None
        for r in runs:
            rpr = r.find(f"{W}rPr")
            if rpr is not None:
                first_rpr = etree.fromstring(etree.tostring(rpr))
                break
        for r in runs:
            p.remove(r)
        lines = new_text.split("\n")
        new_run = etree.SubElement(p, f"{W}r")
        if first_rpr is not None:
            new_run.append(first_rpr)
        for idx, line in enumerate(lines):
            if idx > 0:
                etree.SubElement(new_run, f"{W}br")
            t = etree.SubElement(new_run, f"{W}t")
            t.set(XML_SPACE, "preserve")
            t.text = line
    return replaced


def _make_paragraph(
    text: str, style_id: str | None = None, *, bold: bool = False
) -> etree._Element:
    p = etree.Element(f"{W}p")
    if style_id:
        ppr = etree.SubElement(p, f"{W}pPr")
        pstyle = etree.SubElement(ppr, f"{W}pStyle")
        pstyle.set(f"{W}val", style_id)
    r = etree.SubElement(p, f"{W}r")
    if bold:
        rpr = etree.SubElement(r, f"{W}rPr")
        etree.SubElement(rpr, f"{W}b")
    t = etree.SubElement(r, f"{W}t")
    t.set(XML_SPACE, "preserve")
    t.text = text
    return p


def _make_table(headers: list[str], rows: list[list[str]]) -> etree._Element:
    tbl = etree.Element(f"{W}tbl")
    tbl_pr = etree.SubElement(tbl, f"{W}tblPr")
    tbl_w = etree.SubElement(tbl_pr, f"{W}tblW")
    tbl_w.set(f"{W}w", "9000")
    tbl_w.set(f"{W}type", "dxa")
    borders = etree.SubElement(tbl_pr, f"{W}tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        b = etree.SubElement(borders, f"{W}{side}")
        b.set(f"{W}val", "single")
        b.set(f"{W}sz", "4")
        b.set(f"{W}space", "0")
        b.set(f"{W}color", "CBD5E1")

    def _add_row(cells: list[str], *, header: bool = False) -> None:
        tr = etree.SubElement(tbl, f"{W}tr")
        for cell_text in cells:
            tc = etree.SubElement(tr, f"{W}tc")
            tc_pr = etree.SubElement(tc, f"{W}tcPr")
            if header:
                shd = etree.SubElement(tc_pr, f"{W}shd")
                shd.set(f"{W}val", "clear")
                shd.set(f"{W}color", "auto")
                shd.set(f"{W}fill", "EFF6FF")
            tc.append(_make_paragraph(str(cell_text), bold=header))

    if headers:
        _add_row(headers, header=True)
    for row in rows:
        _add_row(row, header=False)
    return tbl


def _build_section_elements(
    payload: dict[str, Any], style_map: dict[str, str]
) -> list[etree._Element]:
    elements: list[etree._Element] = []
    title = str(payload.get("title") or "").strip()
    subtitle = str(payload.get("subtitle") or "").strip()
    if title:
        elements.append(_make_paragraph(title, style_map["title"]))
    if subtitle:
        elements.append(_make_paragraph(subtitle, style_map["subtitle"]))

    for sec in payload.get("sections") or ():
        if not isinstance(sec, dict):
            continue
        heading = str(sec.get("heading") or "").strip()
        level = sec.get("level", 1)
        h_style = (
            style_map["h1"] if level == 1 else style_map["h2"] if level == 2 else style_map["h3"]
        )
        if heading:
            elements.append(_make_paragraph(heading, h_style))
        for para in sec.get("paragraphs") or ():
            text = str(para).strip()
            if text:
                elements.append(_make_paragraph(text, style_map["normal"]))
        for bullet in sec.get("bullets") or ():
            text = str(bullet).strip()
            if text:
                elements.append(_make_paragraph(f"• {text}", style_map["normal"]))
        table = sec.get("table")
        if isinstance(table, dict):
            headers = [str(h) for h in (table.get("headers") or [])]
            rows = [[str(c) for c in r] for r in (table.get("rows") or []) if isinstance(r, list)]
            if headers or rows:
                elements.append(_make_table(headers, rows))
    return elements


def placeholder_values(payload: dict[str, Any]) -> dict[str, str]:
    values: dict[str, str] = {
        str(k): str(v) for k, v in (payload.get("placeholders") or {}).items()
    }
    if payload.get("title"):
        values.setdefault("title", str(payload["title"]))
        values.setdefault("标题", str(payload["title"]))
    if payload.get("subtitle"):
        values.setdefault("subtitle", str(payload["subtitle"]))
        values.setdefault("副标题", str(payload["subtitle"]))
    return values


def unfilled_placeholders(payload: dict[str, Any], required: list[str]) -> list[str]:
    values = placeholder_values(payload)
    missing = []
    for key in required:
        value = values.get(key, "").strip()
        if not value or _PLACEHOLDER_RE.fullmatch(value):
            missing.append(key)
    return missing


def render_docx_from_template(
    template_bytes: bytes, payload: dict[str, Any], *, inspected: dict[str, Any] | None = None
) -> bytes:
    """Render structured content while preserving template styles and headers."""
    meta = inspect_docx_template(template_bytes) if inspected is None else inspected
    style_map = meta["style_map"]
    values = placeholder_values(payload)

    out_buf = io.BytesIO()
    with _bounded_docx(template_bytes) as src_zip:
        doc_root, body = _read_word_document(src_zip)
        sect_pr = body.find(f"{W}sectPr")
        if meta["mode"] == "placeholder":
            _replace_placeholders_in_xml(doc_root, values)
            elements = _build_section_elements(
                {"sections": payload.get("sections") or []}, style_map
            )
        else:
            for child in list(body):
                if child is not sect_pr:
                    body.remove(child)
            elements = _build_section_elements(payload, style_map)
        for element in elements:
            if sect_pr is not None:
                sect_pr.addprevious(element)
            else:
                body.append(element)
        document_xml = etree.tostring(
            doc_root, xml_declaration=True, encoding="UTF-8", standalone=True
        )
        with zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED) as dst_zip:
            for item in src_zip.infolist():
                if item.filename == "word/document.xml":
                    dst_zip.writestr(item, document_xml)
                    continue
                raw = _read_docx_member(src_zip, item)
                if re.fullmatch(r"word/(?:header|footer)\d*\.xml", item.filename) and values:
                    hf_root = _parse_xml(raw)
                    if _replace_placeholders_in_xml(hf_root, values):
                        raw = etree.tostring(
                            hf_root, xml_declaration=True, encoding="UTF-8", standalone=True
                        )
                dst_zip.writestr(item, raw)
    return out_buf.getvalue()


def render_docx_preview_html(docx_bytes: bytes) -> str:
    """Convert generated .docx bytes into clean HTML for Studio live preview."""
    with _bounded_docx(docx_bytes) as zf:
        try:
            import mammoth

            result = mammoth.convert_to_html(io.BytesIO(docx_bytes))
            if result.value and result.value.strip():
                return result.value
        except Exception:
            pass
        root = _parse_xml(_read_docx_member(zf, "word/document.xml"))
    paras = [_paragraph_text(p).strip() for p in root.findall(f".//{W}p")]
    return "".join(f"<p>{html_escape(line)}</p>" for line in paras if line)


def _validate_slug(slug: str, label: str = "名称") -> str:
    cleaned = slug.strip()
    err = validate_skill_name(cleaned)
    if err:
        raise ValueError(
            f"{label}格式不合法（请使用小写字母、数字和连字符，如 weekly-report）：{err}"
        )
    return cleaned
