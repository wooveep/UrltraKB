"""Retain existing document conversion outputs without an index package or registry."""

from __future__ import annotations

import logging

from ultrakb.compilation_report import report_diagnostic
from ultrakb.converter import convert_document
from ultrakb.execution_capacity import select_execution_mode
from ultrakb.images import convert_pdf_to_pages
from ultrakb.locks import atomic_write_json, atomic_write_text
from ultrakb.source_pages import read_page_selection
from ultrakb.storage.coordination import storage_stage
from ultrakb.storage.diagnostics_store import DiagnosticsStore

logger = logging.getLogger(__name__)


def _persist_conversion_diagnostics(scope, ready, context, diagnostics, *, revision=None) -> None:
    if not diagnostics:
        return
    for item in diagnostics:
        report_diagnostic(item)
    try:
        if revision is not None:
            source_id = revision.source_id
            source_revision_id = revision.revision_id
        else:
            with storage_stage(scope.kb_dir, scope.knowledge.identity, read_only=True) as db:
                row = db.connection.execute(
                    """
                    SELECT s.source_id,
                           (SELECT r.revision_id FROM ukb_source_revisions r
                            WHERE r.source_id = s.source_id
                            ORDER BY r.ordinal DESC LIMIT 1)
                    FROM ukb_sources s
                    WHERE s.source_key = ?
                    """,
                    (str(ready.identity),),
                ).fetchone()
            if row is None:
                return
            source_id, source_revision_id = row[0], row[1]
        execution = getattr(context, "storage_execution", None)
        DiagnosticsStore(scope.kb_dir, scope.knowledge.identity).record_diagnostics(
            source_id,
            diagnostics,
            source_revision_id=source_revision_id,
            execution_id=execution.execution_id if execution is not None else None,
        )
    except Exception:
        logger.warning("Could not persist document conversion diagnostics", exc_info=True)


def convert_native_input(
    scope, ready, baseline, private, doc_name, context, bundle, *, policy=None, revision=None
):
    """Materialize usable input, or return None when the PDF requires retention."""
    snapshot = getattr(context, "snapshot", None)
    snapshot_mode = (
        snapshot.values().get("effective", {}).get("validation_mode")
        if snapshot is not None
        else None
    )
    converted = convert_document(
        ready.source,
        scope.kb_dir,
        staging_dir=baseline.directory,
        private_workspace=baseline.private,
        prepared=ready,
        doc_name=doc_name,
        check_stop=context.check_stop,
        office_identity=(policy or {}).get("office"),
        cnki_identity=(policy or {}).get("cnki"),
        validation_mode=snapshot_mode,
    )
    _persist_conversion_diagnostics(scope, ready, context, converted.diagnostics, revision=revision)
    if converted.retained_only:
        return None
    wiki = baseline.directory / "wiki"
    body = wiki / f"sources/{doc_name}.md"
    native = body.with_suffix(".json")
    decision = converted.processing
    if decision is None:
        raise ValueError("This input has no retained native processing decision")
    if converted.source_path is None:
        pdf = converted.pdf_path or converted.raw_path
        if pdf is None:
            raise ValueError("The conversion did not retain its PDF input")
        pages = convert_pdf_to_pages(
            pdf,
            doc_name,
            wiki / f"sources/images/{doc_name}",
            allow_empty_text=bool(converted.office_path),
        )
        if converted.office_path:
            from ultrakb.office.slide_content import attach_slides, read_slides

            slides = read_slides(converted.office_path)
            if slides:
                pages = attach_slides(pages, slides)
        atomic_write_json(native, pages)
        atomic_write_text(body, read_page_selection(pages)["content"])
    else:
        if not native.is_file():
            atomic_write_json(
                native,
                [{"page": 1, "content": body.read_text(encoding="utf-8"), "images": []}],
            )
        decision = select_execution_mode(
            scope.kb_dir, decision, body, doc_name, scope=private, bundle=bundle
        )
    files = {path.relative_to(wiki).as_posix(): path for path in wiki.rglob("*") if path.is_file()}
    for artifact in (converted.pdf_path, converted.office_path, converted.cnki_path):
        if artifact is not None:
            files["conversion/" + artifact.name] = artifact
    return decision, body, native, files
