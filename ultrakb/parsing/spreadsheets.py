"""Merged-cell-aware native spreadsheet parser for `.xlsx` (openpyxl) and `.xls` (xlrd).

Replaces noisy ``pandas.read_excel`` / ``markitdown`` output (``Unnamed: N``, ``NaN``,
broken merged cells) with clean block-segmented Markdown tables and key-value form
sections per worksheet.
"""

from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Any

from ultrakb.validation_policy import DiagnosticItem


def _format_cell_value(value: Any, *, datemode: int | None = None, ctype: int | None = None) -> str:
    if value is None:
        return ""
    if ctype == 3 and datemode is not None:  # xlrd XL_CELL_DATE
        try:
            import xlrd

            parts = xlrd.xldate_as_tuple(value, datemode)
            if parts[:3] == (0, 0, 0):
                return f"{parts[3]:02d}:{parts[4]:02d}:{parts[5]:02d}"
            if parts[3:] == (0, 0, 0):
                return f"{parts[0]:04d}-{parts[1]:02d}-{parts[2]:02d}"
            return (
                f"{parts[0]:04d}-{parts[1]:02d}-{parts[2]:02d} "
                f"{parts[3]:02d}:{parts[4]:02d}:{parts[5]:02d}"
            )
        except Exception:
            pass
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.6g}"
    if isinstance(value, (_dt.datetime, _dt.date)):
        return value.isoformat(sep=" ") if isinstance(value, _dt.datetime) else value.isoformat()
    text = str(value).strip()
    if text.lower() in {"nan", "none"}:
        return ""
    return " ".join(part.strip() for part in text.splitlines() if part.strip())


def _trim_block(rows: list[list[str]]) -> list[list[str]]:
    """Drop completely empty rows and completely empty columns inside a single block."""
    non_empty_rows = [row for row in rows if any(cell for cell in row)]
    if not non_empty_rows:
        return []
    max_cols = max(len(row) for row in non_empty_rows)
    padded = [row + [""] * (max_cols - len(row)) for row in non_empty_rows]
    keep_cols = [c for c in range(max_cols) if any(row[c] for row in padded)]
    if not keep_cols:
        return []
    return [[row[c] for c in keep_cols] for row in padded]


def _split_blocks_by_blank_rows(grid: list[list[str]]) -> list[list[list[str]]]:
    """Split a worksheet grid by completely empty rows into independent logical blocks."""
    blocks: list[list[list[str]]] = []
    current: list[list[str]] = []
    for row in grid:
        if any(cell for cell in row):
            current.append(row)
        elif current:
            trimmed = _trim_block(current)
            if trimmed:
                blocks.append(trimmed)
            current = []
    if current:
        trimmed = _trim_block(current)
        if trimmed:
            blocks.append(trimmed)
    return blocks


def _escape_md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _is_banner_row(row: list[str]) -> str | None:
    distinct = {cell for cell in row if cell}
    if len(distinct) == 1 and len(row) >= 2:
        return next(iter(distinct))
    return None


def _is_sparse_form_block(rows: list[list[str]]) -> bool:
    """Detect form-like key/value sheets (e.g. approval headers, project summary forms)."""
    if len(rows) < 2:
        return False
    width = len(rows[0])
    if width < 4:
        return False
    # If the first row has >= 40% empty cells (typical of shifted form metadata like
    # "| | | | 填写人 | 张三 | 填写日期 | 2020/04/25 |"), treat as sparse key-value form.
    first_empty_ratio = sum(1 for cell in rows[0] if not cell) / width
    if first_empty_ratio >= 0.4:
        return True
    # Also detect sheets with section divider rows (1 non-empty cell) interleaved with short KV rows
    section_rows = sum(1 for r in rows if len({c for c in r if c}) == 1)
    total_cells = len(rows) * width
    empty_cells = sum(1 for r in rows for c in r if not c)
    return section_rows >= 2 and (empty_cells / total_cells) >= 0.45


_SYMMETRIC_HEADER_PAIRS = frozenset(
    {
        frozenset({"计划", "实际"}),
        frozenset({"预计", "实际"}),
        frozenset({"预算", "实际"}),
        frozenset({"开始", "结束"}),
        frozenset({"开始时间", "结束时间"}),
        frozenset({"计划时间", "实际时间"}),
        frozenset({"是", "否"}),
    }
)
_SYMMETRIC_HEADER_SUFFIXES = (
    "（人时）",
    "(人时)",
    "（人天）",
    "(人天)",
    "成本",
    "费用",
    "工时",
    "偏差",
)


def _is_symmetric_header_pair(left: str, right: str) -> bool:
    if frozenset({left, right}) in _SYMMETRIC_HEADER_PAIRS:
        return True
    return any(
        left.endswith(suffix) and right.endswith(suffix) for suffix in _SYMMETRIC_HEADER_SUFFIXES
    )


def _render_form_block(rows: list[list[str]]) -> str:
    """Render a sparse enterprise form block as clean section headings and key-value bullets."""
    lines: list[str] = []
    for row in rows:
        non_empty = [cell for cell in row if cell]
        if not non_empty:
            continue
        distinct = list(dict.fromkeys(non_empty))
        if len(distinct) == 1:
            lines.append(f"\n### {distinct[0]}\n")
            continue
        if (
            len(non_empty) % 2 == 0
            and all(len(non_empty[i]) <= 24 for i in range(0, len(non_empty), 2))
            and not any(
                _is_symmetric_header_pair(non_empty[i], non_empty[i + 1])
                for i in range(0, len(non_empty), 2)
            )
        ):
            pairs = [f"**{non_empty[i]}**：{non_empty[i + 1]}" for i in range(0, len(non_empty), 2)]
            lines.append("- " + " ｜ ".join(pairs))
        else:
            lines.append("- " + " ｜ ".join(non_empty))
    return "\n".join(lines).strip()


def _render_table_block(rows: list[list[str]], *, sheet_name: str) -> str:
    preamble: list[str] = []
    work = list(rows)
    while len(work) > 1:
        banner = _is_banner_row(work[0])
        if banner is not None:
            if banner != sheet_name:
                preamble.append(f"**{banner}**")
            work = work[1:]
        else:
            break

    if len(work) == 1:
        distinct = list(dict.fromkeys(cell for cell in work[0] if cell))
        if len(distinct) == 1:
            return f"**{distinct[0]}**" if distinct[0] != sheet_name else ""
        return " ｜ ".join(distinct)

    if _is_sparse_form_block(work):
        body = _render_form_block(work)
        return "\n\n".join([*preamble, body]) if preamble else body

    header = work[0]
    body_rows = work[1:]
    col_count = len(header)
    header_cells = [
        _escape_md_cell(cell) if cell else f"列{idx + 1}" for idx, cell in enumerate(header)
    ]

    lines: list[str] = []
    if preamble:
        lines.extend(preamble)
        lines.append("")
    lines.append("| " + " | ".join(header_cells) + " |")
    lines.append("| " + " | ".join(["---"] * col_count) + " |")
    for row in body_rows:
        cells = [_escape_md_cell(row[c] if c < len(row) else "") for c in range(col_count)]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _grid_to_markdown(sheet_name: str, raw_grid: list[list[str]]) -> str:
    blocks = _split_blocks_by_blank_rows(raw_grid)
    if not blocks:
        return ""
    rendered = [
        part for block in blocks if (part := _render_table_block(block, sheet_name=sheet_name))
    ]
    if not rendered:
        return ""
    return f"## {sheet_name}\n\n" + "\n\n".join(rendered)


def _read_xlsx_sheets(path: Path) -> list[tuple[str, list[list[str]]]]:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=False, data_only=True)
    sheets: list[tuple[str, list[list[str]]]] = []
    try:
        for name in wb.sheetnames:
            ws = wb[name]
            max_row = ws.max_row or 0
            max_col = ws.max_column or 0
            if max_row == 0 or max_col == 0:
                continue
            grid: list[list[str]] = []
            for r in range(1, max_row + 1):
                grid.append(
                    [_format_cell_value(ws.cell(r, c).value) for c in range(1, max_col + 1)]
                )
            for merged in ws.merged_cells.ranges:
                r1, c1, r2, c2 = merged.min_row, merged.min_col, merged.max_row, merged.max_col
                anchor = grid[r1 - 1][c1 - 1]
                # Propagate short category/header labels across merged spans, but never
                # duplicate long prose/instruction boxes across every cell in a merge.
                if not anchor or len(anchor) > 40:
                    continue
                for r in range(r1 - 1, min(r2, max_row)):
                    for c in range(c1 - 1, min(c2, max_col)):
                        if not grid[r][c]:
                            grid[r][c] = anchor
            sheets.append((name, grid))
    finally:
        wb.close()
    return sheets


def _read_xls_sheets(path: Path) -> list[tuple[str, list[list[str]]]]:
    import xlrd

    try:
        book = xlrd.open_workbook(str(path), formatting_info=True)
    except NotImplementedError:
        book = xlrd.open_workbook(str(path))
    sheets: list[tuple[str, list[list[str]]]] = []
    for sh in book.sheets():
        if sh.nrows == 0 or sh.ncols == 0:
            continue
        grid: list[list[str]] = []
        for r in range(sh.nrows):
            grid.append(
                [
                    _format_cell_value(
                        sh.cell_value(r, c),
                        datemode=book.datemode,
                        ctype=sh.cell_type(r, c),
                    )
                    for c in range(sh.ncols)
                ]
            )
        for rlo, rhi, clo, chi in getattr(sh, "merged_cells", ()):
            anchor = grid[rlo][clo]
            if not anchor or len(anchor) > 40:
                continue
            for r in range(rlo, min(rhi, sh.nrows)):
                for c in range(clo, min(chi, sh.ncols)):
                    if not grid[r][c]:
                        grid[r][c] = anchor
        sheets.append((sh.name, grid))
    return sheets


def parse_spreadsheet(path: Path) -> tuple[str, list[DiagnosticItem]]:
    """Parse ``.xlsx`` or ``.xls`` into merged-cell-preserving Markdown tables and forms."""
    ext = path.suffix.lower()
    if ext == ".xlsx":
        sheets = _read_xlsx_sheets(path)
    elif ext == ".xls":
        sheets = _read_xls_sheets(path)
    else:
        raise ValueError(f"Unsupported spreadsheet extension: {ext}")

    sections = [md for name, grid in sheets if (md := _grid_to_markdown(name, grid))]
    return "\n\n".join(sections), []


__all__ = ["parse_spreadsheet"]
