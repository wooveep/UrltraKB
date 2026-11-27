"""Shared PDF operations; the application alone binds processing and targets."""

from pathlib import Path
from tempfile import TemporaryDirectory

from ultrakb.compilation_report import report_diagnostic
from ultrakb.config import resolve_effective_config, resolve_validation_mode
from ultrakb.ingest_result import ImportUnitOutcome, IngestResult
from ultrakb.llm_usage import usage_context
from ultrakb.locks import atomic_write_bytes, atomic_write_json, atomic_write_text
from ultrakb.parsing.contracts import LayoutMode
from ultrakb.processing_policy import classify_pdf
from ultrakb.recognition import project_result, read_result
from ultrakb.recognition.policy import build_scan_only_diagnostic, determine_gate, digest
from ultrakb.recognition.store import RecognitionStore
from ultrakb.storage.catalog_store import CatalogConflict, CatalogStore
from ultrakb.storage.diagnostics_store import DiagnosticsStore
from ultrakb.validation_policy import ValidationMode


def preflight_pdf(ready):
    """Reject invalid containers before admission; text coverage is decided by recognition."""
    import pymupdf

    from ultrakb.import_text import ImportTextAssessment, ImportTextRejected

    try:
        with pymupdf.open(ready.path) as pdf:
            if not len(pdf) or pdf.needs_pass:
                raise ValueError("Empty or encrypted PDF")
    except (RuntimeError, ValueError, OSError) as error:
        raise ImportTextRejected(
            ImportTextAssessment(
                ready.digest, "PDF text layer", unavailable="parser_error:" + type(error).__name__
            )
        ) from error


def retain_recognition(
    root, identity, result, *, owner, doc_name, scope=None, bundle=None, reprocessing=None
):
    """Seal a fixed manifest, then atomically bind this request to its sole target."""
    frozen = read_result(root, identity, result.request_id, owner=owner)
    projection = project_result(frozen)
    catalog = CatalogStore(root, identity)
    with TemporaryDirectory(prefix="ultrakb-recognition-") as directory:
        private = Path(directory)
        sources = private / "sources"
        sources.mkdir()
        body, native = sources / f"{doc_name}.md", sources / f"{doc_name}.json"
        marker = private / "recognition.manifest.json"
        atomic_write_text(body, projection.text)
        atomic_write_text(marker, frozen.model_dump_json())
        from ultrakb.recognition.projection import native_pages

        store, files = RecognitionStore(root, identity), {}
        pages = native_pages(frozen, result.manifest_digest, doc_name)
        assets = {f"recognition-assets/{a.digest}.bin": a for a in frozen.assets}
        assets.update({f"images/{doc_name}/page-{p.page:04d}.png": p.image for p in frozen.pages})
        assets.update({f"images/{doc_name}/{f.image.digest}.png": f.image for f in frozen.figures})
        for asset in frozen.assets:
            if (
                asset.media_type.startswith("image/")
                or asset.media_type == "application/octet-stream"
            ):
                from ultrakb.figure_assets import asset_path

                try:
                    suffix = asset_path(
                        store.read_asset(frozen.request_id, asset.digest, owner=owner)
                    ).rsplit("/", 1)[1]
                    assets["recognition-assets/" + suffix] = asset
                except ValueError:
                    pass
        for path, asset in assets.items():
            image = private / path
            atomic_write_bytes(
                image, store.read_asset(frozen.request_id, asset.digest, owner=owner)
            )
            files[path] = image
        atomic_write_json(native, pages)
        blank = all(p.no_body_basis == "pixel_blank" for p in frozen.pages)
        if not projection.text.strip():
            from ultrakb.import_text import ImportTextAssessment

            from .storage_retained_inputs import RetainedContent

            retained = RetainedContent(
                source_revision_id=frozen.source_revision_id,
                assessment=ImportTextAssessment(
                    frozen.original_digest, "PDF text layer", unavailable="no_readable_text"
                ),
                observed_blank=blank,
            )
            retention = private / "retention.json"
            atomic_write_json(retention, retained.model_dump(mode="json"))
            files[retention.name] = retention
        decision = classify_pdf(len(frozen.pages), resolve_effective_config(root)[0])
        if scope is not None and bundle is not None and projection.text.strip():
            from ultrakb.execution_capacity import select_execution_mode

            decision = select_execution_mode(
                root, decision, body, doc_name, scope=scope, bundle=bundle
            )
        if scope is not None:
            from .storage_processing_policy import (
                POLICY_PATH,
                ProcessingPolicy,
                current_processing_policy,
            )

            recipe = ProcessingPolicy(
                values=reprocessing.policy
                if reprocessing
                else current_processing_policy(
                    scope, catalog, catalog.revision(frozen.source_revision_id), doc_name
                ),
                request_id=reprocessing.request_id if reprocessing else None,
            )
            policy_path = private / POLICY_PATH
            atomic_write_json(policy_path, recipe.model_dump(mode="json"))
            files[POLICY_PATH] = policy_path
        processing = catalog.retain_processing(
            frozen.source_revision_id,
            {body.name: body, native.name: native, marker.name: marker, **files},
            body_path=body.name,
            source_path=native.name,
            source_kind="pages",
            fingerprint=digest(["recognized-processing-v1", result.manifest_digest]),
            operation_id="recognition:" + frozen.request_id,
            decision=decision,
            content_state="content"
            if projection.text.strip()
            else "empty"
            if blank
            else "unreadable",
            reprocessing_request_id=reprocessing.request_id if reprocessing else None,
            recognition_request_id=frozen.request_id,
            recognition_owner=owner,
        )
    target = catalog.plan_unit(
        processing.processing_id,
        key="body",
        doc_name=doc_name,
        recognition_owner=owner,
    )
    if target.doc_name != doc_name:
        raise CatalogConflict("Recognition target already has a different document name")
    return target


def main_model_ready(context):
    if context.require_verified_connection:
        from .model_connections import ConnectionRequired, require_verified_connection

        try:
            require_verified_connection(context.snapshot)
        except ConnectionRequired:
            return False
    return context.executor.bindings.configured("compile")


def import_recognized_pdf(
    scope,
    ready,
    context,
    catalog,
    revision,
    previous,
    *,
    operation_id=None,
    previous_request_id=None,
    action=None,
    intent_digest=None,
    expected_source_generation=None,
    expected_unit_generation=None,
    compile_after=True,
    reprocessing=None,
    approved_vlm_attempts=(),
):
    from ultrakb.converter import _sanitize_stem
    from ultrakb.recognition import prepare_pdf
    from ultrakb.recognition_config import settings_from_values

    from .storage_ingestion import compile_stored_unit

    root, identity = scope.kb_dir, catalog.identity
    values = context.snapshot.values()["effective"]
    settings = settings_from_values(values)
    from ultrakb.recognition_config import VisionConfig

    vision_config = VisionConfig.model_validate(values.get("vision") or {})
    if settings.vision:
        settings = settings.model_copy(
            update={
                "vision_profile": digest(
                    [
                        context.executor.bindings.public_identity({"vision"}),
                        vision_config.max_output_tokens,
                    ]
                ),
            }
        )
    permission = context.recognition_permission
    adapter = context.recognition_ocr if permission == "allowed" else None
    switching_to_local = (
        action == "switch_route" and settings.ocr == "auto" and settings.route == "local_light"
    )
    if values.get("parser_provider") == "vlm_ocr" and not switching_to_local:
        from ultrakb.recognition.vlm_bridge import configured_vlm_ocr

        vlm = configured_vlm_ocr(root)
        adapter = vlm if permission == "allowed" else None
        settings = settings.model_copy(
            update={
                "ocr": "auto" if vlm is not None else "off",
                "route": "cloud_full",
                "profile": digest(vlm.profile.model_dump(mode="json")) if vlm else "vlm_ocr",
            }
        )
    if (
        adapter is None
        and settings.ocr == "auto"
        and settings.route == "cloud_full"
        and permission == "allowed"
    ):
        connection = context.snapshot.values().get("recognition_connections", {}).get("ocr")
        if connection and connection["key"]:
            from ultrakb.recognition.cloud import CloudOCR
            from ultrakb.recognition_config import OcrConfig

            configured = OcrConfig.model_validate(
                context.snapshot.values()["effective"].get("ocr") or {}
            )
            adapter = CloudOCR(
                root,
                identity,
                endpoint=connection["endpoint"],
                api_key=connection["key"],
                model=configured.model,
                previous_request_id=previous_request_id,
                resubmit_unknown=action == "resubmit_unknown",
                collect_only=action == "collect_assets",
            )
    if (
        adapter is None
        and settings.ocr == "auto"
        and settings.route == "local_light"
        and permission == "allowed"
    ):
        from ultrakb.recognition.local import LocalOCR, LocalOcrUnavailable

        try:
            adapter = LocalOCR()
        except LocalOcrUnavailable:
            from ultrakb.recognition.rapidocr_bridge import (
                RapidOcrRecognitionAdapter,
                is_rapidocr_installed,
            )

            adapter = RapidOcrRecognitionAdapter() if is_rapidocr_installed() else None
    if (
        adapter is None
        and permission == "allowed"
        and values.get("parser_provider") == "rapidocr_local"
    ):
        from ultrakb.recognition.rapidocr_bridge import (
            RapidOcrRecognitionAdapter,
            is_rapidocr_installed,
        )

        if is_rapidocr_installed():
            adapter = RapidOcrRecognitionAdapter()
    if action == "reparse_local":
        adapter = None
    if action == "collect_assets" and (
        settings.route != "cloud_full" or values.get("parser_provider") == "vlm_ocr"
    ):
        raise ValueError(
            "Asset collection requires the original paired cloud endpoint; no local OCR is started"
        )
    doc_name = (
        previous.doc_name
        if previous
        else (f"{_sanitize_stem(ready.source.stem)}-{revision.source_id[:8]}")
    )
    operation = operation_id or digest(
        [
            "pdf-import-v1",
            context.usage_task_id or context._activity_task_id,
            revision.revision_id,
            settings.model_dump(mode="json"),
        ]
    )
    store = RecognitionStore(root, identity)
    main_ready = main_model_ready(context) if compile_after else False
    reserved = False
    if main_ready:
        from ultrakb.llm_execution import ModelBudgetExceeded

        try:
            context.executor.budget.preserve(
                "compile", context.executor.policy.compile_reserve_calls + 1
            )
            reserved = True
            context.executor.recognition_compile_reserve_owned = True
        except ModelBudgetExceeded:
            pass
    try:
        with (
            store.scope(operation, resume=True) as owner,
            usage_context(
                source_id=revision.source_id,
                source_revision_id=revision.revision_id,
            ),
        ):
            vision = None
            if (
                settings.vision
                and (not main_ready or reserved)
                and action not in {"collect_assets", "reparse_local"}
            ):
                from ultrakb.recognition.vision import VisionDescriber

                vision = VisionDescriber(
                    context.executor,
                    max_calls=settings.max_vision_calls,
                    max_output_tokens=vision_config.max_output_tokens,
                )
            result = prepare_pdf(
                root,
                identity,
                revision.revision_id,
                operation_id=operation,
                settings=settings,
                owner=owner,
                ocr=adapter,
                execution=context.storage_execution,
                cancelled=context.cancelled,
                permission=permission,
                vision=vision,
                previous_request_id=previous_request_id,
                action=action,
                intent_digest=intent_digest,
                expected_source_generation=expected_source_generation,
                expected_unit_generation=expected_unit_generation,
                approved_vlm_attempts=approved_vlm_attempts,
            )
            context.check_stop()
            target = retain_recognition(
                root,
                identity,
                result,
                owner=owner,
                doc_name=doc_name,
                scope=scope,
                bundle=context.executor.bindings.credentials() if main_ready else None,
                reprocessing=reprocessing,
            )
            from ultrakb.recognition.action_store import bind_input

            bind_input(
                store,
                owner,
                target.unit_revision_id,
                context.storage_execution.execution_id,
                operation_id=operation,
            )
            if result.gate in {"ready", "ready_with_gaps"} and main_ready:
                compiled = compile_stored_unit(scope, ready, context, catalog, revision, target)[0]
                return record_outcome(store, result.request_id, compiled, owner)
            frozen_result = read_result(root, identity, result.request_id, owner=owner)
            validation_mode = resolve_validation_mode(context.snapshot.values()["effective"])
            effective_gate = determine_gate(
                frozen_result.classification,
                frozen_result.evidence,
                frozen_result.gaps,
                validation_mode=validation_mode,
            )
            retained_only_lenient = (
                validation_mode is ValidationMode.LENIENT
                and adapter is None
                and effective_gate == LayoutMode.RETAINED_ONLY.value
                and frozen_result.classification in {"scan_only", "unresolved"}
            )
            status = (
                LayoutMode.RETAINED_ONLY.value
                if retained_only_lenient
                else result.gate
                if result.gate not in {"ready", "ready_with_gaps"}
                else ("awaiting_model_configuration")
            )
            if not compile_after and result.gate in {"ready", "ready_with_gaps"}:
                status = "recognition_retained"
            processing = catalog.processing(target.processing_id)
            if retained_only_lenient:
                diag = build_scan_only_diagnostic(str(ready.identity), frozen_result.classification)
                report_diagnostic(diag)
                try:
                    DiagnosticsStore(root, identity).record_diagnostics(
                        revision.source_id,
                        [diag],
                        source_revision_id=revision.revision_id,
                        unit_id=target.unit_id,
                        unit_revision_id=target.unit_revision_id,
                        execution_id=context.storage_execution.execution_id,
                    )
                except Exception:
                    pass
            observed_blank = all(p.no_body_basis == "pixel_blank" for p in frozen_result.pages)
            published_unit = scope.knowledge.published_unit(target.unit_id)
            outcome = ImportUnitOutcome(
                target.unit_id,
                status,
                target.unit_revision_id,
                successful_revision_id=published_unit.unit_revision_id if published_unit else None,
                successful_source_revision_id=(
                    published_unit.source_revision_id if published_unit else None
                ),
                knowledge_revision_id=(
                    scope.knowledge.publication.revision_id if published_unit else None
                ),
                view_id=scope.view_id,
                doc_name=doc_name,
                name=ready.source.name,
                pages=len(frozen_result.pages),
                processing=processing.decision.model_dump(mode="json"),
                unfinished=()
                if retained_only_lenient
                else ("recognition",)
                if status == "paused_required_body_gap"
                else (("connection_setup",) if status == "awaiting_model_configuration" else ()),
                message=(
                    "资料已保存，未生成知识：PDF 所有页面均为空白。"
                    if observed_blank
                    else "资料已保存，未生成知识：原件及固定识别结果可读。" + status
                ),
                recovery_point=result.request_id,
            )
            quality_tags: tuple[str, ...] = (
                ("blank_original" if observed_blank else "no_reliable_text",)
                if result.gate in {"paused_required_body_gap", "no_usable_content"}
                else ()
            )
            if retained_only_lenient:
                quality_tags = (*quality_tags, LayoutMode.RETAINED_ONLY.value)
            outcome_result = IngestResult(
                str(ready.identity),
                "added" if retained_only_lenient else "blocked",
                (),
                input_version=ready.digest,
                source_id=revision.source_id,
                source_revision_id=revision.revision_id,
                units=(outcome,),
                unfinished=outcome.unfinished,
                quality=quality_tags,
                message=outcome.message,
            )
            return record_outcome(store, result.request_id, outcome_result, owner)
    finally:
        if reserved:
            context.executor.budget.release("compile")
            context.executor.recognition_compile_reserve_owned = False


def record_outcome(store, request_id, result, owner):
    import json
    from dataclasses import asdict

    store.record_outcome(
        request_id,
        json.dumps(asdict(result), ensure_ascii=False, sort_keys=True).encode(),
        owner,
    )
    return result


def decode_outcome(payload):
    from pydantic import TypeAdapter

    return TypeAdapter(IngestResult).validate_json(payload)
