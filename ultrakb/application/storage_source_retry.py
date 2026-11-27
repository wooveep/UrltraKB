"""Resume admitted work from CAS, without reopening the original external path."""

import asyncio
import tempfile
import time
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from urllib.parse import unquote

from ultrakb.inputs import PreparedImage, PreparedInput
from ultrakb.storage.blobs import read_bytes
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.coordination import storage_stage
from ultrakb.storage.execution_store import ExecutionStore

from .execution import ExecutionContext
from .source_retry import RetryTargetChanged
from .storage_ingestion import confirm_import_usage, process_admitted


@contextmanager
def retained_input(catalog, revision):
    with tempfile.TemporaryDirectory(prefix="ultrakb-retained-input-") as temporary:
        directory, images = Path(temporary), {}
        with storage_stage(catalog.root, catalog.identity, read_only=True) as db:
            for index, file in enumerate(revision.files):
                path = directory / str(index) / Path(file.path).name
                path.parent.mkdir()
                path.write_bytes(read_bytes(db, file.digest))
                if file.kind == "main":
                    main, digest = path, file.digest
                else:
                    reference = unquote(file.path.removeprefix("sidecars/"))
                    images[reference] = PreparedImage(path, path, file.digest)
        ready = PreparedInput(main, main, digest, images, main)
        try:
            yield ready
        finally:
            ready.conversion_tasks.close()


def _retry_vlm_recognition(scope, catalog, revision, unit, context):
    original = next(file for file in revision.files if file.kind == "main")
    if (
        unit.key != "body"
        or unit.source_revision_id != revision.revision_id
        or not original.path.lower().endswith(".pdf")
        or context.recognition_permission != "allowed"
    ):
        return None
    from ultrakb.storage.recognition_binding import pending_vlm_revalidation, require_binding

    root = scope.kb_dir
    with storage_stage(root, catalog.identity, read_only=True) as db:
        gate = require_binding(db, unit.processing_id)
        needs_revalidation = gate in {"ready", "ready_with_gaps"} and pending_vlm_revalidation(
            db, unit.processing_id
        )
    if (
        gate != "paused_required_body_gap"
        and not needs_revalidation
        and (
            gate in {"ready", "ready_with_gaps"}
            or catalog.processing(unit.processing_id).content_state != "unreadable"
        )
    ):
        return None

    from ultrakb.recognition.vlm_bridge import configured_vlm_ocr

    from .recognition_actions import continue_recognition, preview_recognition

    with context.snapshot.activate() if context.snapshot is not None else nullcontext():
        if configured_vlm_ocr(root) is None:
            return None
        preview = preview_recognition(root, revision.source_id, scope=scope)
    if (
        preview.source_revision_id != revision.revision_id
        or preview.unit_revision_id != unit.unit_revision_id
    ):
        raise RetryTargetChanged("The recognition target changed; review the remaining work again")
    return continue_recognition(root, preview, context=context, scope=scope)


def retry_stored_source(
    scope,
    source_id,
    *,
    unit_id,
    context,
    source_revision_id,
    unit_revision_id,
):
    root, identity = scope.kb_dir, scope.knowledge.identity
    catalog = CatalogStore(root, identity)
    source = catalog.source(source_id)
    if source.removed:
        raise RetryTargetChanged("The source was withdrawn; historical evidence retained")
    if source_revision_id is not None and source_revision_id != source.revision_id:
        raise RetryTargetChanged("Source target changed; check the remaining work again")
    revision = catalog.revision(source.revision_id)
    units = catalog.source_units(source_id)
    if unit_id is not None:
        units = tuple(unit for unit in units if unit.unit_id == unit_id)
        if not units or units[0].source_revision_id != source.revision_id:
            raise RetryTargetChanged("Worksheet target changed; check the remaining work again")
    if unit_revision_id is not None and (
        len(units) != 1 or units[0].unit_revision_id != unit_revision_id
    ):
        raise RetryTargetChanged("Processing target changed; check the remaining work again")
    from ultrakb.storage.reprocessing_store import ReprocessingStore

    if request := ReprocessingStore(root, identity).latest(revision.revision_id):
        from .storage_reprocessing import reprocess_stored_source, request_complete

        if not request_complete(scope, catalog, request, units=units):
            return reprocess_stored_source(
                scope, source_id, version=request.request_id, context=context, unit_id=unit_id
            )
    context = context or ExecutionContext()
    if context.storage_identity not in (None, identity):
        raise ValueError("Source retry belongs to another database generation")
    context.storage_identity = identity
    if len(units) == 1 and not source.contribution_empty:
        recognized = _retry_vlm_recognition(scope, catalog, revision, units[0], context)
        if recognized is not None:
            return confirm_import_usage(
                replace(recognized, source=source.source_key), context, root, identity
            )
    if (
        context.storage_execution is None
        and context.resume_storage_execution_id is None
        and context.parent_usage_task_id is None
    ):
        store = ExecutionStore(root, identity)
        candidate_id = store.source_execution(source.revision_id)
        if candidate_id is not None:
            candidate_exec = store.execution(candidate_id)
            candidate_budget = store.budget(candidate_exec.model_budget_id)
            expired = (
                candidate_budget.deadline_at is not None
                and candidate_budget.deadline_at <= time.time()
            )
            exhausted = (
                candidate_budget.max_calls is not None
                and candidate_budget.used >= candidate_budget.max_calls
            )
            if not expired and not exhausted:
                context.resume_storage_execution_id = candidate_id
                context._auto_resume_source = True  # type: ignore[attr-defined]
    result = None
    try:
        with (
            context.begin(root) as bundle,
            retained_input(catalog, revision) as ready,
        ):
            result = process_admitted(
                scope, ready, context, bundle, None, catalog, revision, unit_id=unit_id
            )
            context._storage_result = (
                "completed"
                if result.status in {"added", "skipped"}
                else "cancelled"
                if result.status == "stopped"
                else "failed"
            )
    except (Exception, asyncio.CancelledError):
        if result is None:
            raise
        result = replace(result, unfinished=(*result.unfinished, "confirm execution cleanup"))
    return confirm_import_usage(replace(result, source=source.source_key), context, root, identity)
