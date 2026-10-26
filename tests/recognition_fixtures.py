"""Readable, generated PDF inputs with answers fixed independently of recognizers.

No downloaded customer material, model output, or placeholder gray images belong
in this corpus. Calibration and acceptance use different words and numbers.
"""

import hashlib
import json
from pathlib import Path

import pymupdf

CORPUS_SEED = 20261026
ANSWERS = {
    "calibration": (
        "Pump AX17 operates at 10 kPa. Do not exceed 25 C. Code: AX_17.",
        "设备编号甲十七，压力为十千帕。禁止超过二十五度。",
    ),
    "acceptance": (
        "Archive policy: retain 63 records for 18 months. Deletion is disabled. ID RZ_804.",
        "档案保存期限十八个月，保留六十三条记录。禁止删除原始材料。",
    ),
}


def _page(pdf, text="", *, hidden=False):
    page = pdf.new_page(width=595, height=842)
    if text:
        page.insert_textbox(
            pymupdf.Rect(42, 80, 552, 720),
            text,
            fontname="china-s" if any(ord(c) > 127 for c in text) else "helv",
            fontsize=19,
            render_mode=3 if hidden else 0,
        )
    return page


def scan_image(text):
    with pymupdf.open() as pdf:
        return _page(pdf, text).get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5)).tobytes("png")


def make_pdf(path, kind="scan", *, split="calibration", pages=None):
    """Generate both visible pixels and (when requested) an independent text layer."""
    english, chinese = ANSWERS[split]
    with pymupdf.open() as pdf:
        texts = pages if pages is not None else (english, chinese)
        if kind == "blank":
            _page(pdf)
        elif kind in {"diagram", "diagram_raster"}:
            page = _page(pdf)
            page.draw_rect((80, 100, 180, 200), color=(0, 0, 1), fill=(0, 0, 1))
            page.draw_circle((360, 150), 50, color=(1, 0, 0), fill=(1, 0, 0))
            page.draw_line((180, 150), (310, 150), color=(0, 0, 0), width=3)
            if kind == "diagram_raster":
                pixels = page.get_pixmap().tobytes("png")
                pdf.delete_page(0)
                page = _page(pdf)
                page.insert_image(page.rect, stream=pixels)
        else:
            if kind in {"cover_scan", "long_cover_scan", "two_line_cover_scan"}:
                cover = _page(pdf, "Manual" if kind == "cover_scan" else "")
                if kind == "long_cover_scan":
                    cover.insert_text(
                        (42, 72),
                        "OPERATING MANUAL: Product safety and installation guide for Acme Pumps.",
                    )
                if kind == "two_line_cover_scan":
                    cover.insert_text(
                        (42, 200),
                        "Acme equipment operating manual.\nSafety and installation reference.",
                        fontsize=19,
                    )
            for ordinal, text in enumerate(texts, 1):
                native = kind == "native" or kind == "mixed" and ordinal == 1
                if native:
                    _page(pdf, text + "\n" + text)
                    continue
                page = _page(pdf)
                page.insert_image(page.rect, stream=scan_image(text))
                if kind == "numbered_scan":
                    page.insert_text((290, 815), str(ordinal))
                if kind in {"hidden", "bad_hidden", "shifted_hidden"}:
                    page.insert_textbox(
                        (42, 400 if kind == "shifted_hidden" else 80, 552, 720),
                        "\ufffd" * 60 if kind == "bad_hidden" else text,
                        fontsize=19,
                        fontname="china-s" if any(ord(c) > 127 for c in text) else "helv",
                        render_mode=3,
                    )
        data = pdf.tobytes(garbage=4, deflate=True, no_new_id=True)
    path = Path(path)
    path.write_bytes(data)
    return path


def write_corpus(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    entries = []
    for split in ANSWERS:
        for kind in (
            "scan",
            "native",
            "mixed",
            "cover_scan",
            "numbered_scan",
            "hidden",
            "bad_hidden",
            "blank",
            "diagram",
        ):
            path = make_pdf(directory / f"{split}-{kind}.pdf", kind, split=split)
            with pymupdf.open(path) as pdf:
                count = len(pdf)
                for number, page in enumerate(pdf, 1):
                    page.get_pixmap().save(directory / f"{path.stem}-{number}.png")
            entries.append(
                {
                    "file": path.name,
                    "split": split,
                    "kind": kind,
                    "pages": count,
                    "bytes": path.stat().st_size,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "truth": list(ANSWERS[split]) if kind not in {"blank", "diagram"} else [],
                }
            )
    manifest = {"seed": CORPUS_SEED, "truth_source": "generator literals", "samples": entries}
    (directory / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest
