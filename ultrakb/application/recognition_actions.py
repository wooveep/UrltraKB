"""Frozen user previews and explicit new rounds, shared by CLI, HTTP and desktop."""

from typing import Literal
from uuid import uuid4

from pydantic import Field, field_validator

from ultrakb.knowledge_scope import resolve_scope
from ultrakb.lifecycle import read_lifecycle
from ultrakb.recognition.policy import digest
from ultrakb.recognition.store import RecognitionStore
from ultrakb.source_records import Digest, Record, RecordId
from ultrakb.storage.catalog_store import CatalogConflict, CatalogStore
from ultrakb.storage.coordination import storage_stage

from .execution import ExecutionContext
from .recognition import decode_outcome, import_recognized_pdf

Action = Literal[
    "continue_gaps",
    "switch_route",
    "resubmit_unknown",
    "reprocess_all",
    "downstream_only",
    "collect_assets",
    "reparse_local",
]


class RecognitionPreview(Record):
    operation_id: RecordId
    generation: str
    source_id: RecordId
    source_revision_id: RecordId
    unit_revision_id: RecordId | None
    processing_id: RecordId | None
    request_id: RecordId | None
    source_generation: int = Field(ge=0)
    unit_generation: int = Field(ge=0)
    publication_id: str | None
    settings_digest: Digest
    action: Action = "continue_gaps"
    parent_application_task_id: RecordId | None = None
    vlm_resubmission: "VlmResubmission | None" = None


class VlmResubmission(Record):
    attempt_ids: tuple[RecordId, ...]
    pages: tuple[int, ...]
    max_ocr_calls: int
    max_model_calls: int | None

    @field_validator("attempt_ids", "pages", mode="before")
    @classmethod
    def read_json_arrays(cls, value):
        return tuple(value) if isinstance(value, list) else value


def _vlm_resubmission(db, request_id, values):
    from ultrakb.config_validation import validate_model_policy
    from ultrakb.recognition.cloud_state import unresolved_page_attempts
    from ultrakb.recognition_config import settings_from_values

    targets = unresolved_page_attempts(db, request_id) if request_id else []
    if not targets:
        raise ValueError("There are no unknown OCR submissions to resubmit")
    return VlmResubmission(
        attempt_ids=tuple(attempt_id for attempt_id, _ in targets),
        pages=tuple(sorted({page for _, page in targets})),
        max_ocr_calls=settings_from_values(values).max_ocr_calls,
        max_model_calls=validate_model_policy(values).get("max_calls"),
    )


def _settings_digest(kb_dir, values):
    from ultrakb.recognition_config import OcrConfig, VisionConfig

    settings = [
        OcrConfig.model_validate(values.get("ocr") or {}).model_dump(mode="json"),
        VisionConfig.model_validate(values.get("vision") or {}).model_dump(mode="json"),
    ]
    if values.get("parser_provider") == "vlm_ocr":
        from ultrakb.config import resolve_parser_configs

        config = resolve_parser_configs(kb_dir)[1]["vlm_ocr"]
        settings.append(
            {
                "parser_provider": config.provider_id,
                "enabled": config.enabled,
                "endpoint": config.endpoint,
                "model": config.model,
                "timeout_seconds": config.timeout_seconds,
            }
        )
    return digest(settings)


def preview_recognition(
    kb_dir, source_id, *, action="continue_gaps", request_id=None, operation_id=None, scope=None
):
    from ultrakb.config import resolve_effective_config

    scope = resolve_scope(kb_dir, scope)
    catalog = CatalogStore(kb_dir, scope.knowledge.identity)
    source = catalog.source(source_id)
    if source.removed:
        raise CatalogConflict("The source was removed")
    revision = catalog.revision(source.revision_id)
    if not next(f.path for f in revision.files if f.kind == "main").lower().endswith(".pdf"):
        raise ValueError("Recognition actions apply only to original PDF sources")
    unit = catalog.unit_for_source(source_id, key="body")
    values = resolve_effective_config(kb_dir)[0]
    with storage_stage(kb_dir, catalog.identity, read_only=True) as db:
        if request_id is None:
            latest = db.connection.execute(
                "SELECT request_id FROM ukb_recognition_requests WHERE source_revision_id=? "
                "ORDER BY rowid DESC LIMIT 1",
                (source.revision_id,),
            ).fetchone()
            request_id = latest[0] if latest else None
        if request_id is None and unit is not None:
            binding = db.connection.execute(
                "SELECT request_id FROM ukb_processing_recognition WHERE processing_id=?",
                (unit.processing_id,),
            ).fetchone()
            request_id = binding[0] if binding else None
        if (
            request_id is not None
            and not db.connection.execute(
                "SELECT 1 FROM ukb_recognition_requests WHERE request_id=? AND "
                "source_revision_id=?",
                (request_id, source.revision_id),
            ).fetchone()
        ):
            raise ValueError("Recognition request does not belong to this exact source revision")
        parent = (
            db.connection.execute(
                "SELECT e.application_task_id FROM ukb_recognition_runs r JOIN ukb_executions e "
                "ON e.execution_id=r.execution_id WHERE r.request_id=? "
                "ORDER BY r.rowid DESC LIMIT 1",
                (request_id,),
            ).fetchone()
            if request_id
            else None
        )
        vlm_resubmission = (
            _vlm_resubmission(db, request_id, values)
            if action == "resubmit_unknown" and values.get("parser_provider") == "vlm_ocr"
            else None
        )
    return RecognitionPreview(
        operation_id=operation_id or uuid4().hex,
        generation=catalog.identity.generation,
        source_id=source_id,
        source_revision_id=source.revision_id,
        unit_revision_id=unit.unit_revision_id if unit else None,
        processing_id=unit.processing_id if unit else None,
        request_id=request_id,
        source_generation=source.generation,
        unit_generation=unit.generation if unit else 0,
        publication_id=scope.publication_id,
        settings_digest=_settings_digest(kb_dir, values),
        action=action,
        parent_application_task_id=parent[0] if parent else None,
        vlm_resubmission=vlm_resubmission,
    )


def continue_recognition(kb_dir, preview, *, context=None, scope=None):
    scope = resolve_scope(kb_dir, scope)
    identity = scope.knowledge.identity
    preview = RecognitionPreview.model_validate_json(preview.model_dump_json())
    if preview.generation != identity.generation:
        raise CatalogConflict("The knowledge base was restored or replaced after preview")
    intent_fields = preview.model_dump(mode="json")
    if preview.vlm_resubmission is None:
        intent_fields.pop("vlm_resubmission")
    intent = digest(intent_fields)
    store = RecognitionStore(kb_dir, identity)
    from ultrakb.recognition.recovery import reconcile

    reconcile(store)
    from ultrakb.recognition.action_store import outcome as action_outcome

    if saved := action_outcome(store, preview.operation_id, intent):
        return decode_outcome(saved)
    if saved := store.outcome(preview.operation_id, intent):
        return decode_outcome(saved)
    catalog = CatalogStore(kb_dir, identity)
    with read_lifecycle(kb_dir, database_identity=identity):
        source = catalog.source(preview.source_id)
        unit = catalog.unit_for_source(preview.source_id, key="body")
        with storage_stage(kb_dir, identity, read_only=True) as db:
            own_target = db.connection.execute(
                "SELECT unit_revision_id FROM ukb_recognition_requests WHERE operation_id=?",
                (preview.operation_id,),
            ).fetchone()
        expected_unit = preview.unit_revision_id
        expected_source_generation = preview.source_generation
        if own_target is not None and unit is not None and own_target[0] == unit.unit_revision_id:
            expected_unit = own_target[0]
            expected_source_generation += 1
        from ultrakb.recognition.action_store import publication_matches

        if (source.revision_id, source.generation, unit.unit_revision_id if unit else None) != (
            preview.source_revision_id,
            expected_source_generation,
            expected_unit,
        ) or not publication_matches(
            store, preview.operation_id, preview.publication_id, scope.publication_id, scope.view_id
        ):
            raise CatalogConflict("The recognition preview changed; prepare a fresh preview")
        context = context or ExecutionContext()
        context.storage_identity = identity
        context.budget_route, context.operation_id, context.action = (
            "new_user_round",
            preview.operation_id,
            preview.action,
        )
        context.parent_usage_task_id = (
            preview.parent_application_task_id or context.parent_usage_task_id
        )
        context.recognition_phase = True
        with context.begin(kb_dir):
            values = context.snapshot.values()["effective"]
            if _settings_digest(kb_dir, values) != preview.settings_digest:
                raise CatalogConflict("Recognition settings changed after preview")
            if preview.action == "resubmit_unknown" and values.get("parser_provider") == "vlm_ocr":
                if preview.vlm_resubmission is None:
                    raise CatalogConflict("Prepare a fresh preview of the unknown OCR submissions")
                if own_target is None:
                    with storage_stage(kb_dir, identity, read_only=True) as db:
                        approval = _vlm_resubmission(db, preview.request_id, values)
                    if approval != preview.vlm_resubmission:
                        raise CatalogConflict("Unknown OCR submissions or their budget changed")
            if preview.action == "downstream_only":
                if unit is None:
                    raise ValueError("There is no fixed downstream target to continue")
                from .recognition_downstream import continue_downstream

                return continue_downstream(scope, preview, context, intent)
            if preview.action in {"collect_assets", "reparse_local"}:
                from .recognition_maintenance import maintain_recognition

                return maintain_recognition(scope, preview, context, intent)
            from .storage_source_retry import retained_input

            with retained_input(catalog, catalog.revision(source.revision_id)) as ready:
                return import_recognized_pdf(
                    scope,
                    ready,
                    context,
                    catalog,
                    catalog.revision(source.revision_id),
                    unit,
                    operation_id=preview.operation_id,
                    previous_request_id=None
                    if preview.action == "reprocess_all"
                    else preview.request_id,
                    action=preview.action,
                    intent_digest=intent,
                    expected_source_generation=preview.source_generation,
                    expected_unit_generation=preview.unit_generation,
                    approved_vlm_attempts=(
                        preview.vlm_resubmission.attempt_ids if preview.vlm_resubmission else ()
                    ),
                )
