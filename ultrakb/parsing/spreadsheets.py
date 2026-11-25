"""Merged-cell-aware native spreadsheet parser for `.xlsx` (openpyxl) and `.xls` (xlrd).

Replaces noisy ``pandas.read_excel`` / ``markitdown`` output (``Unnamed: N``, ``NaN``,
broken merged cells) with clean, trimmed GitHub-Flavored Markdown tables per worksheet.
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


def _trim_grid(grid: list[list[str]]) -> list[list[str]]:
    """Drop completely empty rows and completely empty columns."""
    non_empty_rows = [row for row in grid if any(cell for cell in row)]
    if not non_empty_rows:
        return []
    max_cols = max(len(row) for row in non_empty_rows)
    padded = [row + [""] * (max_cols - len(row)) for row in non_empty_rows]
    keep_cols = [c for c in range(max_cols) if any(row[c] for row in padded)]
    if not keep_cols:
        return []
    return [[row[c] for c in keep_cols] for row in padded]


def _escape_md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _grid_to_markdown(sheet_name: str, raw_grid: list[list[str]]) -> str:
    grid = _trim_grid(raw_grid)
    if not grid:
        return ""

    # Detect single-banner title rows (e.g., all non-empty cells identical across merged title row)
    # placed above the real multi-column table header.
    preamble: list[str] = []
    while len(grid) > 1:
        distinct = {cell for cell in grid[0] if cell}
        if len(distinct) == 1 and len(grid[0]) >= 2:
            title_text = next(iter(distinct))
            if title_text != sheet_name:
                preamble.append(f"**{title_text}**")
            grid = grid[1:]
        else:
            break

    header = grid[0]
    body = grid[1:]
    col_count = len(header)
    header_cells = [
        _escape_md_cell(cell) if cell else f"列{idx + 1}" for idx, cell in enumerate(header)
    ]

    lines = [f"## {sheet_name}"]
    if preamble:
        lines.append("")
        lines.extend(preamble)
    lines.append("")
    lines.append("| " + " | ".join(header_cells) + " |")
    lines.append("| " + " | ".join(["---"] * col_count) + " |")
    for row in body:
        cells = [_escape_md_cell(row[c] if c < len(row) else "") for c in range(col_count)]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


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
                if not anchor:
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
            if not anchor:
                continue
            for r in range(rlo, min(rhi, sh.nrows)):
                for c in range(clo, min(chi, sh.ncols)):
                    if not grid[r][c]:
                        grid[r][c] = anchor
        sheets.append((sh.name, grid))
    return sheets


def parse_spreadsheet(path: Path) -> tuple[str, list[DiagnosticItem]]:
    """Parse ``.xlsx`` or ``.xls`` into merged-cell-preserving Markdown tables."""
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
