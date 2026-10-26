"""Authored layout facts, fixed before OCR; all pages become actual raster scans."""

import pymupdf

LAYOUT_TRUTH = {
    "calibration": {
        "table": {
            "cells": [
                ["Valve", "Pressure", "Limit"],
                ["AX17", "10 kPa", "25 C"],
                ["BX42", "18 kPa", "31 C"],
            ],
            "required_structure": "table row and column relationships",
        },
        "formula": {
            "lines": ["Force and pressure", "P = F / A", "F = 17 kN", "A = 25 m^2"],
            "required_structure": "formula operators and operands",
        },
        "columns": {
            "columns": [
                ["North pump", "Pressure is 17 kPa.", "Never reverse leads."],
                ["South valve", "Keep 25 C maximum.", "Code BX_42 is active."],
            ],
            "required_structure": "read each column top to bottom before the next column",
        },
        "screenshot": {
            "heading": "DEVICE CONTROL",
            "lines": [
                "Device AX17",
                "Pressure is 10 kPa",
                "Maximum temperature is 25 C",
                "Reverse mode is disabled",
            ],
            "required_structure": None,
        },
        "unreadable": {
            "original_lines": [
                "Critical payload UX_729. Pressure is 46 kPa. Keep polarity unchanged."
            ],
            "degradation": "render original text to 12 by 17 pixels before full-page embedding",
            "readable": False,
            "required_structure": None,
        },
    },
    "acceptance": {
        "table": {
            "cells": [
                ["Device", "Flow", "Maximum", "State"],
                ["RZ804", "63 L/min", "18 C", "Closed"],
                ["KQ529", "47 L/min", "22 C", "Open"],
                ["MP276", "82 L/min", "34 C", "Locked"],
            ],
            "required_structure": "table row and column relationships",
        },
        "formula": {
            "lines": ["Velocity model", "V = D / T", "D = 63 m", "T = 18 s"],
            "required_structure": "formula operators and operands",
        },
        "columns": {
            "columns": [
                ["Upper rack", "Retain 63 records.", "Period: 18 months."],
                ["Middle shelf", "Code RZ_804.", "Access: read only."],
                ["Lower drawer", "Archive 82 files.", "Deletion disabled."],
            ],
            "required_structure": "read each column top to bottom before the next column",
        },
        "screenshot": {
            "heading": "ARCHIVE PANEL",
            "lines": [
                "Archive RZ804",
                "Records retained: 63",
                "Retention: 18 months",
                "Deletion is disabled",
            ],
            "required_structure": None,
        },
        "unreadable": {
            "original_lines": ["Store 91 records for 27 months. Never erase archive YT_583."],
            "degradation": "render original text to 12 by 17 pixels before full-page embedding",
            "readable": False,
            "required_structure": None,
        },
    },
}


def append_raster_layout(pdf, kind, split):
    truth = LAYOUT_TRUTH[split][kind]
    with pymupdf.open() as source:
        page = source.new_page(width=595, height=842)
        if kind == "table":
            cells = truth["cells"]
            width = 511 / len(cells[0])
            top = 100 if split == "calibration" else 180
            for row_number, row in enumerate(cells):
                for column, text in enumerate(row):
                    x, y = 42 + column * width, top + row_number * 64
                    page.draw_rect((x, y, x + width, y + 64), color=(0, 0, 0))
                    page.insert_text((x + 10, y + 39), text, fontsize=18, fontname="helv")
        elif kind == "formula":
            for number, text in enumerate(truth["lines"]):
                page.insert_text((60, 110 + number * 80), text, fontsize=25, fontname="helv")
        elif kind == "columns":
            columns = truth["columns"]
            width = 535 / len(columns)
            for column, lines in enumerate(columns):
                for row_number, text in enumerate(lines):
                    page.insert_text(
                        (30 + column * width, 130 + row_number * 65),
                        text,
                        fontsize=14 if len(columns) == 2 else 12,
                        fontname="helv",
                    )
        elif kind == "screenshot":
            # Synthetic UI pixels, not a claim of native desktop acceptance.
            page.draw_rect((45, 70, 550, 640), color=(0.5, 0.5, 0.5), fill=(0.96, 0.96, 0.96))
            color = (0.05, 0.15, 0.4) if split == "calibration" else (0.4, 0.18, 0.05)
            page.draw_rect((45, 70, 550, 155), color=color, fill=color)
            page.insert_text((70, 123), truth["heading"], fontsize=23, color=(1, 1, 1))
            for number, text in enumerate(truth["lines"]):
                page.insert_text((75, 220 + number * 75), text, fontsize=20, fontname="helv")
            page.draw_rect((345, 550, 520, 607), color=(0.7, 0.7, 0.7), fill=(0.85, 0.85, 0.85))
            page.insert_text((368, 587), "Read only", fontsize=20)
        elif kind == "unreadable":
            page.insert_textbox((42, 80, 552, 720), "\n".join(truth["original_lines"]), fontsize=19)
        scale = 0.02 if kind == "unreadable" else 1.5
        pixels = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("png")
    rendered = pdf.new_page(width=595, height=842)
    rendered.insert_image(rendered.rect, stream=pixels)
