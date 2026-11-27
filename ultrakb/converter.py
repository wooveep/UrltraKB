"""Document conversion pipeline for UltraKB."""

from __future__ import annotations

import logging
import re
import shutil
import unicodedata
from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

import pymupdf

from ultrakb.compilation_report import report_diagnostic
from ultrakb.config import (
    resolve_effective_config,
    resolve_parser_configs,
    resolve_validation_mode,
)
from ultrakb.images import convert_pdf_with_images, extract_base64_images
from ultrakb.inputs import PreparedInput
from ultrakb.locks import (
    LockCancelled,
    PrivateMaterialization,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
)
from ultrakb.mutation import RecoveryRequired
from ultrakb.parsing.contracts import LayoutMode, ParsedDocument, ParsedPage, ParseOptions
from ultrakb.parsing.registry import create_default_parser_registry
from ultrakb.processing_policy import ProcessingDecision, classify_markdown_tokens, classify_pdf
from ultrakb.source_records import TextDecoding
from ultrakb.text_measurement import measure_markdown
from ultrakb.validation_policy import (
    DiagnosticItem,
    PipelineStage,
    SuggestedAction,
    ValidationMode,
    ValidationSeverity,
    parse_validation_mode,
)

logger = logging.getLogger(__name__)

_EXTERNAL_PARSER_PROVIDERS = frozenset({"rapidocr_local", "vlm_ocr"})


@dataclass
class ConvertResult:
    """Result returned by :func:`convert_document`."""

    raw_path: Path | None = None
    source_path: Path | None = None
    is_long_doc: bool = False
    skipped: bool = False
    file_hash: str | None = None  # For deferred hash registration
    doc_name: str | None = None  # Stable wiki name (collision-resistant)
    source_identity: str | None = None  # Frozen alongside the prepared bytes
    processing: ProcessingDecision | None = None
    pdf_path: Path | None = None
    office_path: Path | None = None
    cnki_path: Path | None = None
    diagnostics: tuple[DiagnosticItem, ...] = ()
    parser_provider: str | None = None
    retained_only: bool = False


def _portable_path(resolved_path: Path, resolved_kb: Path) -> str:
    """Format already resolved identities without consulting live symlinks."""
    if resolved_path.is_relative_to(resolved_kb):
        return resolved_path.relative_to(resolved_kb).as_posix()
    return resolved_path.as_posix()


_SAFE_STEM_RE = re.compile(r"[^\w\-]+")
_SUFFIX_LEN = 8


def _sanitize_stem(stem: str) -> str:
    normalized = unicodedata.normalize("NFKC", stem)
    return _SAFE_STEM_RE.sub("-", normalized).strip("-") or "document"


def get_pdf_page_count(path: Path) -> int:
    """Return the number of pages in the PDF at *path* using pymupdf."""
    with pymupdf.open(str(path)) as doc:
        return doc.page_count


_AUTO_CHUNK_EXTENSIONS = frozenset(
    {".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".md", ".markdown"}
)


def _materialize_parsed_document(
    parsed: ParsedDocument,
    *,
    doc_name: str,
    sources_dir: Path,
    images_dir: Path,
    config: dict,
    source_ext: str,
    pdf_page_count: int | None = None,
) -> tuple[str, Path, ProcessingDecision]:
    """Persist a ``ParsedDocument`` into standard wiki source markdown, JSON, and image assets."""
    from ultrakb.parsing.builtin_light import LONG_MARKDOWN_CHUNK_THRESHOLD, chunk_long_markdown

    image_refs_by_page: dict[int | None, list[dict[str, str]]] = {}
    markdown = parsed.markdown
    for asset in parsed.assets:
        target_path = images_dir / asset.filename
        if asset.storage_path is not None and asset.storage_path.is_file():
            if asset.storage_path.resolve() != target_path.resolve():
                shutil.copy2(asset.storage_path, target_path)
        elif asset.data is not None:
            atomic_write_bytes(target_path, asset.data)
        rel_path = f"sources/images/{doc_name}/{asset.filename}"
        image_refs_by_page.setdefault(asset.page_number, []).append({"path": rel_path})
        markdown = markdown.replace(
            f"]({asset.filename})", f"](images/{doc_name}/{asset.filename})"
        )

    raw_titles = parsed.metadata.get("page_titles") if isinstance(parsed.metadata, dict) else None
    page_titles: list[str] = (
        [str(t) for t in raw_titles] if isinstance(raw_titles, (list, tuple)) else []
    )
    unpaged_assets = [asset for asset in parsed.assets if asset.page_number is None]

    if parsed.pages:
        page_records: list[dict] = []
        assigned_unpaged: set[str] = set()
        pages = parsed.pages
        if pdf_page_count is not None:
            by_number = {page.page_number: page for page in pages}
            pages = tuple(
                by_number[number] if number in by_number else ParsedPage(number, "")
                for number in range(1, pdf_page_count + 1)
            )
        for idx, page in enumerate(pages, start=1):
            page_md = page.markdown
            page_images = list(image_refs_by_page.get(page.page_number, []))
            for asset in parsed.assets:
                if asset.page_number == page.page_number or asset.page_number is None:
                    page_md = page_md.replace(
                        f"]({asset.filename})", f"](images/{doc_name}/{asset.filename})"
                    )
            for asset in unpaged_assets:
                rel_path = f"sources/images/{doc_name}/{asset.filename}"
                if asset.filename in page_md and rel_path not in assigned_unpaged:
                    page_images.append({"path": rel_path})
                    assigned_unpaged.add(rel_path)
            record: dict = {
                "page": idx,
                "unit_kind": "page",
                "content": page_md,
                "images": page_images,
            }
            if idx - 1 < len(page_titles) and page_titles[idx - 1]:
                record["title"] = page_titles[idx - 1]
            page_records.append(record)
        for asset in unpaged_assets:
            rel_path = f"sources/images/{doc_name}/{asset.filename}"
            if rel_path not in assigned_unpaged and page_records and pdf_page_count is None:
                page_records[0]["images"].append({"path": rel_path})
        if pdf_page_count is not None:
            markdown = "\n\n---\n\n".join(row["content"] for row in page_records if row["content"])
    elif source_ext in _AUTO_CHUNK_EXTENSIONS and len(markdown) > LONG_MARKDOWN_CHUNK_THRESHOLD:
        chunks = chunk_long_markdown(markdown)
        all_images = [img for imgs in image_refs_by_page.values() for img in imgs]
        assigned_paths: set[str] = set()
        page_records = []
        for idx, (heading, chunk) in enumerate(chunks, start=1):
            chunk_images = [
                img
                for img in all_images
                if Path(img["path"]).name in chunk and img["path"] not in assigned_paths
            ]
            assigned_paths.update(img["path"] for img in chunk_images)
            page_records.append(
                {
                    "page": idx,
                    "unit_kind": "page",
                    "title": heading,
                    "content": chunk,
                    "images": chunk_images,
                }
            )
        for img in all_images:
            if img["path"] not in assigned_paths and page_records:
                page_records[0]["images"].append(img)
    else:
        all_images = [img for imgs in image_refs_by_page.values() for img in imgs]
        page_records = [
            {
                "page": 1,
                "unit_kind": "page",
                "content": markdown,
                "images": all_images,
            }
        ]

    atomic_write_json(sources_dir / f"{doc_name}.json", page_records, ensure_ascii=False)
    dest_md = sources_dir / f"{doc_name}.md"
    atomic_write_text(dest_md, markdown)

    if pdf_page_count is not None:
        processing = classify_pdf(pdf_page_count, config)
    else:
        processing = classify_markdown_tokens(measure_markdown(markdown))
    return markdown, dest_md, processing


def _convert_with_parser_registry(
    prepared: Path,
    src: Path,
    kb_dir: Path,
    *,
    doc_name: str,
    raw_dest: Path,
    file_hash: str,
    source_identity: str,
    sources_dir: Path,
    images_dir: Path,
    config: dict,
    validation_mode: ValidationMode,
    preferred_provider: str,
    parser_configs: dict,
    fallback_reason: str | None = None,
    pdf_page_count: int | None = None,
    enable_ocr: bool = False,
) -> ConvertResult:
    registry = create_default_parser_registry(
        configs=parser_configs,
        preferred_provider=preferred_provider,
    )
    options = ParseOptions(
        validation_mode=validation_mode,
        preferred_provider=preferred_provider,
        asset_output_dir=images_dir,
        enable_ocr=enable_ocr,
    )
    parsed = registry.parse(prepared, options=options, preferred_provider=preferred_provider)
    if (
        validation_mode is ValidationMode.STRICT
        and preferred_provider != "builtin_light"
        and parsed.provider_id != preferred_provider
    ):
        raise RuntimeError(
            f"Configured parser provider {preferred_provider!r} failed in strict mode "
            f"(fell back to {parsed.provider_id!r})"
        )
    diagnostics = list(parsed.diagnostics)
    if pdf_page_count is not None and parsed.layout_mode is not LayoutMode.RETAINED_ONLY:
        numbers = {page.page_number for page in parsed.pages}
        invalid_pages = len(numbers) != len(parsed.pages) or any(
            number > pdf_page_count for number in numbers
        )
        if invalid_pages or not any(page.markdown.strip() for page in parsed.pages):
            if validation_mode is ValidationMode.STRICT:
                raise ValueError("解析器没有返回可与原件核对的 PDF 页码和正文。")
            if parsed.provider_id != "builtin_light":
                parsed = registry.parse(
                    prepared,
                    options=replace(options, preferred_provider="builtin_light", enable_ocr=False),
                    preferred_provider="builtin_light",
                )
                diagnostics.append(
                    DiagnosticItem(
                        code="pdf_parser_unverified_pages",
                        severity=ValidationSeverity.SOFT_WARNING,
                        stage=PipelineStage.PARSING.value,
                        message="增强解析结果无法与原件页码核对，已改用内置解析器。",
                        target_path=str(src),
                        recoverable=True,
                        suggested_action=SuggestedAction.CONFIGURE_PARSER.value,
                    )
                )
                diagnostics.extend(parsed.diagnostics)
    retained_only = parsed.layout_mode is LayoutMode.RETAINED_ONLY
    if pdf_page_count is not None:
        numbers = {page.page_number for page in parsed.pages}
        if len(numbers) != len(parsed.pages) or any(number > pdf_page_count for number in numbers):
            raise ValueError("解析器返回的 PDF 页码与原件不一致。")
        usable_pages = {page.page_number for page in parsed.pages if page.markdown.strip()}
        if not usable_pages or enable_ocr and len(usable_pages) != pdf_page_count:
            if not retained_only:
                diagnostics.append(
                    DiagnosticItem(
                        code="pdf_parser_incomplete_body",
                        severity=ValidationSeverity.SOFT_WARNING,
                        stage=PipelineStage.PARSING.value,
                        message="解析结果缺少可核对的 PDF 正文，已保留原件。",
                        target_path=str(src),
                        recoverable=True,
                        suggested_action=SuggestedAction.CONFIGURE_PARSER.value,
                    )
                )
            retained_only = True
        elif len(numbers) != pdf_page_count:
            diagnostics.append(
                DiagnosticItem(
                    code="pdf_parser_page_gap",
                    severity=ValidationSeverity.SOFT_WARNING,
                    stage=PipelineStage.PARSING.value,
                    message="解析结果缺少部分页，已按原件页码保留位置。",
                    target_path=str(src),
                    recoverable=True,
                    suggested_action=SuggestedAction.RETRY_ITEM.value,
                )
            )
    if fallback_reason and not any(d.code == "parser_fallback_builtin_light" for d in diagnostics):
        diagnostics.insert(
            0,
            DiagnosticItem(
                code="parser_fallback_builtin_light",
                severity=ValidationSeverity.AUTO_REPAIRED,
                stage=PipelineStage.PARSING.value,
                message=(
                    f"Office/LibreOffice 转换不可用或失败（{fallback_reason}），"
                    "已自动降级内置轻量解析器继续导入"
                ),
                target_path=str(src),
                repair_action="fallback_to_builtin_light",
                recoverable=True,
                suggested_action=SuggestedAction.CONFIGURE_PARSER.value,
            ),
        )
    for item in diagnostics:
        report_diagnostic(item)
    if retained_only and pdf_page_count is not None:
        return ConvertResult(
            raw_path=raw_dest,
            file_hash=file_hash,
            doc_name=doc_name,
            source_identity=source_identity,
            diagnostics=tuple(diagnostics),
            parser_provider=parsed.provider_id,
            retained_only=True,
        )
    _, dest_md, processing = _materialize_parsed_document(
        parsed,
        doc_name=doc_name,
        sources_dir=sources_dir,
        images_dir=images_dir,
        config=config,
        source_ext=src.suffix.lower(),
        pdf_page_count=pdf_page_count,
    )
    return ConvertResult(
        raw_path=raw_dest,
        source_path=dest_md,
        file_hash=file_hash,
        doc_name=doc_name,
        source_identity=source_identity,
        processing=processing,
        is_long_doc=processing.execution_mode == "segmented",
        diagnostics=tuple(diagnostics),
        parser_provider=parsed.provider_id,
    )


def convert_document(
    src: Path,
    kb_dir: Path,
    *,
    staging_dir: Path | None = None,
    prepared: PreparedInput | None = None,
    doc_name: str | None = None,
    decoding: TextDecoding | None = None,
    resource_policy=None,
    check_stop: Callable[[], None] = lambda: None,
    office_identity=None,
    cnki_identity=None,
    private_workspace: PrivateMaterialization | None = None,
    validation_mode: ValidationMode | str | None = None,
) -> ConvertResult:
    """Convert a fixed input version while retaining its original identity."""
    if (
        private_workspace is None
        or staging_dir is None
        or doc_name is None
        or not private_workspace.permits_scope(staging_dir)
    ):
        raise ValueError(
            "Private conversion requires its owned workspace and explicit document name"
        )
    from ultrakb.inputs import prepared_input

    if prepared is not None:
        return _convert_prepared_document(
            src,
            kb_dir,
            staging_dir=staging_dir,
            ready=prepared,
            doc_name=doc_name,
            decoding=decoding,
            resource_policy=resource_policy,
            check_stop=check_stop,
            office_identity=office_identity,
            cnki_identity=cnki_identity,
            private_workspace=private_workspace,
            validation_mode=validation_mode,
        )
    with prepared_input(src) as ready:
        return _convert_prepared_document(
            src,
            kb_dir,
            staging_dir=staging_dir,
            ready=ready,
            doc_name=doc_name,
            decoding=decoding,
            resource_policy=resource_policy,
            check_stop=check_stop,
            office_identity=office_identity,
            cnki_identity=cnki_identity,
            private_workspace=private_workspace,
            validation_mode=validation_mode,
        )


def _convert_prepared_document(
    src: Path,
    kb_dir: Path,
    *,
    staging_dir: Path | None = None,
    ready: PreparedInput,
    doc_name: str | None = None,
    decoding: TextDecoding | None = None,
    resource_policy=None,
    check_stop: Callable[[], None] = lambda: None,
    office_identity=None,
    cnki_identity=None,
    private_workspace: PrivateMaterialization | None = None,
    validation_mode: ValidationMode | str | None = None,
) -> ConvertResult:
    """Convert retained input bytes into an owned private materialization."""
    prepared, file_hash = ready.path, ready.digest
    config = resolve_effective_config(kb_dir)[0]
    resolved_mode = (
        parse_validation_mode(validation_mode)
        if validation_mode is not None
        else resolve_validation_mode(config)
    )
    from ultrakb.import_text import preflight_import_text, validate_text_preflight

    ext = src.suffix.lower()
    active_provider, parser_configs = resolve_parser_configs(kb_dir)
    external_pdf = ext == ".pdf" and active_provider in _EXTERNAL_PARSER_PROVIDERS
    assessment = preflight_import_text(
        kb_dir,
        ready,
        check_stop=check_stop,
        cnki_identity=cnki_identity,
        validation_mode=resolved_mode,
    )
    # A missing text layer is an OCR input. Corrupt or protected PDFs still fail validation.
    needs_ocr = external_pdf and assessment.unavailable == "no_readable_text"
    validate_text_preflight(ready, assessment, retain_only=needs_ocr, policy=resolved_mode)
    pdf_page_count = get_pdf_page_count(prepared) if external_pdf else None
    if pdf_page_count == 0:
        raise ValueError(f"PDF has no pages: {src.name}")
    source_identity = _portable_path(ready.identity, kb_dir.resolve())
    with nullcontext():
        # ------------------------------------------------------------------
        # Load config & state
        # ------------------------------------------------------------------
        validation_mode = resolved_mode
        processing = None
        artifact_root = staging_dir if staging_dir is not None else kb_dir
        if not isinstance(doc_name, str) or _sanitize_stem(doc_name) != doc_name:
            raise ValueError("Invalid normalized document name")

        # ------------------------------------------------------------------
        # 2. Copy to raw/
        # ------------------------------------------------------------------
        raw_dir = artifact_root / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        if staging_dir is None and ready.identity.is_relative_to(raw_dir.resolve()):
            # Watch mode: the file already lives in raw/ — don't copy/rename.
            raw_dest = ready.source
        else:
            raw_dest = raw_dir / f"{doc_name}{src.suffix.lower()}"
            shutil.copy2(prepared, raw_dest)

        # ------------------------------------------------------------------
        # 3. External parser provider / Office / CNKI / PDF routing
        # ------------------------------------------------------------------
        from ultrakb.inputs import (
            CNKI_SOURCE_EXTENSIONS,
            OFFICE_SOURCE_EXTENSIONS,
            TEXT_SOURCE_EXTENSIONS,
        )

        sources_dir = artifact_root / "wiki" / "sources"
        images_dir = artifact_root / "wiki" / "sources" / "images" / doc_name

        if (
            active_provider in _EXTERNAL_PARSER_PROVIDERS
            and ext not in CNKI_SOURCE_EXTENSIONS
            and ext not in TEXT_SOURCE_EXTENSIONS
        ):
            sources_dir.mkdir(parents=True, exist_ok=True)
            images_dir.mkdir(parents=True, exist_ok=True)
            return _convert_with_parser_registry(
                prepared,
                src,
                kb_dir,
                doc_name=doc_name,
                raw_dest=raw_dest,
                file_hash=file_hash,
                source_identity=source_identity,
                sources_dir=sources_dir,
                images_dir=images_dir,
                config=config,
                validation_mode=validation_mode,
                preferred_provider=active_provider,
                parser_configs=parser_configs,
                pdf_page_count=pdf_page_count,
                enable_ocr=needs_ocr,
            )

        pdf_input = prepared if ext == ".pdf" else None
        internal_pdf = office_path = cnki_path = None
        if ext == ".doc":
            from ultrakb.parsing.mhtml_doc import is_mhtml_or_html_doc

            if is_mhtml_or_html_doc(prepared):
                sources_dir.mkdir(parents=True, exist_ok=True)
                images_dir.mkdir(parents=True, exist_ok=True)
                return _convert_with_parser_registry(
                    prepared,
                    src,
                    kb_dir,
                    doc_name=doc_name,
                    raw_dest=raw_dest,
                    file_hash=file_hash,
                    source_identity=source_identity,
                    sources_dir=sources_dir,
                    images_dir=images_dir,
                    config=config,
                    validation_mode=validation_mode,
                    preferred_provider="builtin_light",
                    parser_configs=parser_configs,
                )
        if ext in OFFICE_SOURCE_EXTENSIONS:
            from ultrakb.office.convert import convert_office

            internal_pdf = raw_dir / f"{doc_name}.pdf"
            try:
                office_path = convert_office(
                    kb_dir,
                    prepared,
                    internal_pdf,
                    check_stop=check_stop,
                    expected_identity=office_identity,
                    validation_mode=validation_mode,
                )
                pdf_input = internal_pdf
            except (LockCancelled, RecoveryRequired):
                raise
            except Exception as exc:
                if validation_mode is ValidationMode.STRICT:
                    raise
                logger.warning(
                    "Office conversion failed for %s (%s); falling back via ParserRegistry",
                    src.name,
                    exc,
                )
                sources_dir.mkdir(parents=True, exist_ok=True)
                images_dir.mkdir(parents=True, exist_ok=True)
                fallback_provider = (
                    "local_libreoffice"
                    if active_provider == "local_libreoffice"
                    else "builtin_light"
                )
                return _convert_with_parser_registry(
                    prepared,
                    src,
                    kb_dir,
                    doc_name=doc_name,
                    raw_dest=raw_dest,
                    file_hash=file_hash,
                    source_identity=source_identity,
                    sources_dir=sources_dir,
                    images_dir=images_dir,
                    config=config,
                    validation_mode=validation_mode,
                    preferred_provider=fallback_provider,
                    parser_configs=parser_configs,
                    fallback_reason=str(exc),
                )
        elif ext in CNKI_SOURCE_EXTENSIONS:
            from ultrakb.cnki.convert import prepare_cnki

            pdf, record = prepare_cnki(
                kb_dir, ready, check_stop=check_stop, expected_identity=cnki_identity
            )
            internal_pdf = raw_dir / f"{doc_name}.pdf"
            cnki_path = internal_pdf.with_suffix(".cnki.json")
            atomic_write_bytes(internal_pdf, pdf.read_bytes())
            atomic_write_bytes(cnki_path, record.read_bytes())
            pdf_input = internal_pdf
        if pdf_input is not None:
            page_count = get_pdf_page_count(pdf_input)
            processing = classify_pdf(page_count, config)
            if processing.execution_mode == "segmented":
                logger.info(
                    "PDF uses segmented compilation (%d physical pages): %s",
                    page_count,
                    src.name,
                )
                return ConvertResult(
                    raw_path=raw_dest,
                    is_long_doc=True,
                    file_hash=file_hash,
                    doc_name=doc_name,
                    source_identity=source_identity,
                    processing=processing,
                    pdf_path=internal_pdf,
                    office_path=office_path,
                    cnki_path=cnki_path,
                )

        # ------------------------------------------------------------------
        # 4/5. Convert to Markdown
        # ------------------------------------------------------------------
        sources_dir.mkdir(parents=True, exist_ok=True)
        images_dir.mkdir(parents=True, exist_ok=True)

        if ext in TEXT_SOURCE_EXTENSIONS:
            from ultrakb.processing_policy import classify_markdown_tokens
            from ultrakb.text_formats import normalize_text_document

            if src.suffix.lower() in {".html", ".htm"} and resource_policy is None:
                from ultrakb.remote_assets import resolve_resource_policy

                resource_policy = resolve_resource_policy(kb_dir)
            frozen = normalize_text_document(
                ready,
                doc_name,
                artifact_root / "wiki",
                decoding=decoding,
                resource_policy=resource_policy,
            )
            markdown = frozen.text
            processing = classify_markdown_tokens(frozen.tokens)
            atomic_write_json(
                sources_dir / f"{doc_name}.content.json",
                frozen.model_dump(mode="json"),
                ensure_ascii=False,
            )
        elif pdf_input is not None:
            # Use pymupdf dict-mode for PDFs: text + images inline at correct positions
            page_records: list[dict] = []
            markdown = convert_pdf_with_images(
                pdf_input,
                doc_name,
                images_dir,
                page_records=page_records,
                **({"allow_empty_text": True} if office_path else {}),
            )
            if office_path:
                from ultrakb.office.slide_content import attach_slides, read_slides
                from ultrakb.source_contract import note_relative_pages
                from ultrakb.source_pages import read_page_selection

                slides = read_slides(office_path)
                if slides:
                    page_records = attach_slides(page_records, slides)
                    markdown = read_page_selection(note_relative_pages(page_records))["content"]
            atomic_write_json(sources_dir / f"{doc_name}.json", page_records, ensure_ascii=False)
        else:
            if ext in {".xlsx", ".xls"}:
                from ultrakb.parsing.spreadsheets import parse_spreadsheet

                markdown, _ = parse_spreadsheet(prepared)
            else:
                # Non-PDF, non-MD: use markitdown (docx, pptx, etc.).
                from markitdown import MarkItDown

                mid = MarkItDown()
                result = mid.convert(str(prepared), keep_data_uris=True)
                markdown = result.text_content
                markdown = extract_base64_images(markdown, doc_name, images_dir)

        dest_md = sources_dir / f"{doc_name}.md"
        atomic_write_text(dest_md, markdown)

        return ConvertResult(
            raw_path=raw_dest,
            source_path=dest_md,
            file_hash=file_hash,
            doc_name=doc_name,
            source_identity=source_identity,
            processing=processing,
            pdf_path=internal_pdf,
            office_path=office_path,
            cnki_path=cnki_path,
            is_long_doc=processing is not None and processing.execution_mode == "segmented",
        )
