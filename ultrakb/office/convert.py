"""Freeze one isolated Office conversion; all subsequent reads use these bytes."""

import sys
import time
from pathlib import Path
from typing import Callable

import pymupdf

from ultrakb.compilation_report import report_diagnostic
from ultrakb.config import resolve_effective_config, resolve_validation_mode
from ultrakb.locks import atomic_write_json
from ultrakb.mutation import _copy_file_atomic
from ultrakb.office.font_observation import observe_fonts
from ultrakb.office.inventory import digest
from ultrakb.office.policy import LOAD_OPTIONS, PDF_OPTIONS, office_environment
from ultrakb.office.processes import run_supervised
from ultrakb.office.records import OfficeConversion, WorkerResult
from ultrakb.office.runtime import processing_identity, require_runtime
from ultrakb.office.workspace import office_directory
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    ValidationMode,
    ValidationSeverity,
    parse_validation_mode,
)


def _check_pdf_header(
    data: bytes,
    *,
    strict: bool,
    source: Path,
    diagnostics: list[str],
    label: str,
) -> None:
    if data.startswith(b"%PDF-1.7"):
        return
    if not strict and data.startswith(b"%PDF-"):
        version_line = data[:16].split(b"\n", 1)[0].decode("ascii", errors="replace").strip()
        diagnostics.append(
            f"{label} exported {version_line} instead of PDF 1.7; accepted in lenient mode."
        )
        report_diagnostic(
            DiagnosticItem(
                code="office_non_pdf17_accepted",
                severity=ValidationSeverity.AUTO_REPAIRED,
                stage=PipelineStage.PARSING.value,
                message=f"{label} 导出版本为 {version_line}（非 PDF 1.7），宽松模式已自动兼容继续",
                target_path=str(source),
                repair_action="accepted_non_pdf17",
            )
        )
        return
    raise ValueError(f"{label} did not produce PDF 1.7")


def convert_office(
    kb_dir: Path,
    source: Path,
    pdf: Path,
    *,
    check_stop: Callable[[], None],
    expected_identity: dict | None = None,
    validation_mode: ValidationMode | str | None = None,
) -> Path:
    mode = (
        parse_validation_mode(validation_mode)
        if validation_mode is not None
        else resolve_validation_mode(resolve_effective_config(kb_dir)[0])
    )
    strict = mode is ValidationMode.STRICT
    identity = processing_identity(kb_dir)
    if expected_identity is not None and identity != expected_identity:
        raise ValueError("Office processing policy changed after the import was planned")
    check_stop()
    root, manifest, actual_probe = require_runtime(
        kb_dir, check_stop=check_stop, task_root=source.parent
    )
    if processing_identity(kb_dir) != identity:
        raise ValueError("Office runtime changed during its validation")
    started = time.monotonic()
    with office_directory(source.parent, prefix="ultrakb-office-task-") as directory:
        environment = office_environment(directory)
        if sys.platform == "linux":
            from ultrakb.office.fontconfig import build_fontconfig

            fontconfig = directory / "fonts.conf"
            fontconfig.write_text(
                build_fontconfig(root / "share/fonts", directory / "font-cache"),
                encoding="utf-8",
            )
            environment.update(
                FONTCONFIG_FILE=str(fontconfig), XDG_CACHE_HOME=str(directory / "cache")
            )
        request = {
            "input": str(source.resolve()),
            "soffice": str(root.resolve() / manifest.soffice),
            "timeout": identity["timeout"],
            "load_options": LOAD_OPTIONS,
            "pdf_options": PDF_OPTIONS,
        }
        run_supervised(
            root, manifest.python, manifest.launcher, directory, request, environment, check_stop
        )
        details = WorkerResult.model_validate_json(
            (directory / "result.json").read_text()
        ).model_dump(mode="json")
        output = directory / "output.pdf"
        if details["slides"]:
            with pymupdf.open() as assembled:
                for slide in details["slides"]:
                    part = directory / f"slide-{slide['ordinal']}.pdf"
                    _check_pdf_header(
                        part.read_bytes(),
                        strict=strict,
                        source=source,
                        diagnostics=details["diagnostics"],
                        label="A slide export",
                    )
                    with pymupdf.open(part) as single:
                        if single.page_count != 1 or single.needs_pass:
                            raise ValueError("Cannot verify the slide-to-page mapping")
                        assembled.insert_pdf(single)
                assembled.save(output)
        _check_pdf_header(
            output.read_bytes(),
            strict=strict,
            source=source,
            diagnostics=details["diagnostics"],
            label="Office",
        )
        with pymupdf.open(output) as document:
            if document.page_count < 1 or document.needs_pass:
                raise ValueError("Office generated an unreadable PDF")
            if details["slides"]:
                if len(details["slides"]) != document.page_count:
                    raise ValueError("Slide map and frozen PDF page counts disagree")
                for slide, page in zip(details["slides"], document):
                    slide["body"] = page.get_text()
            spans = [
                span
                for page in document
                for block in page.get_text("dict")["blocks"]
                for line in block.get("lines", [])
                for span in line["spans"]
            ]
            details.update(
                pages=document.page_count,
                pdf_digest=digest(output),
                pdf_fonts=sorted({span["font"] for span in spans}),
                **observe_fonts(details.pop("requested_fonts"), spans),
            )
        check_stop()
        unresolved = sum(item["status"] != "matched" for item in details["font_observations"])
        if unresolved:
            details["diagnostics"].append(
                f"{unresolved} font runs could not be matched uniquely to visible PDF text; "
                "unmatched runs may include deleted text. No replacement is inferred for them."
            )
        _copy_file_atomic(output, pdf)
        provenance = pdf.with_suffix(".office.json")
        record = OfficeConversion.model_validate(
            {
                **details,
                "version": manifest.version,
                "build_id": manifest.build_id,
                "python_version": manifest.python_version,
                "runtime_fingerprint": manifest.fingerprint,
                "processing_identity": identity,
                "probe": actual_probe,
                "archive": manifest.archive.model_dump(mode="json"),
                "source_archive": manifest.source.model_dump(mode="json"),
                "fonts": manifest.fonts,
                "licenses": manifest.licenses,
                "elapsed_seconds": time.monotonic() - started,
                "input_digest": digest(source),
            }
        )
        atomic_write_json(provenance, record.model_dump(mode="json"), ensure_ascii=False)
        return provenance
