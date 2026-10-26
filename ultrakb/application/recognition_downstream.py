"""Continue an existing fixed input without invoking recognition or allocating a target."""

from ultrakb.ingest_result import ImportUnitOutcome, IngestResult
from ultrakb.recognition.action_store import bind_input, record
from ultrakb.recognition.store import RecognitionStore
from ultrakb.storage.catalog_store import CatalogStore
from ultrakb.storage.coordination import storage_stage
from ultrakb.storage.recognition_binding import require_gate

from .recognition import main_model_ready
from .storage_ingestion import compile_stored_unit
from .storage_source_retry import retained_input


def continue_downstream(scope, preview, context, intent):
    root, identity = scope.kb_dir, scope.knowledge.identity
    store, catalog = RecognitionStore(root, identity), CatalogStore(root, identity)
    unit = catalog.unit_revision(preview.unit_revision_id)
    revision = catalog.revision(preview.source_revision_id)
    with store.scope(preview.operation_id, resume=True) as owner:
        bind_input(
            store,
            owner,
            unit.unit_revision_id,
            context.storage_execution.execution_id,
            operation_id=preview.operation_id,
        )
        with storage_stage(root, identity, read_only=True) as db:
            require_gate(db, unit.processing_id)
        with retained_input(catalog, revision) as ready:
            if main_model_ready(context):
                result = compile_stored_unit(scope, ready, context, catalog, revision, unit)[0]
            else:
                result = IngestResult(
                    str(ready.identity),
                    "blocked",
                    (),
                    source_id=revision.source_id,
                    source_revision_id=revision.revision_id,
                    units=(
                        ImportUnitOutcome(
                            unit.unit_id,
                            "awaiting_model_configuration",
                            unit.unit_revision_id,
                            doc_name=unit.doc_name,
                            unfinished=("compilation",),
                        ),
                    ),
                    unfinished=("compilation",),
                    message="Configure the main model to continue compilation",
                )
            context.check_stop()
            return record(store, owner, preview.operation_id, intent, result)
