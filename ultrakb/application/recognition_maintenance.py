"""Explicit asset collection or local reparsing, with no downstream model calls."""

from ultrakb.storage.catalog_store import CatalogStore

from .recognition import import_recognized_pdf
from .storage_source_retry import retained_input


def maintain_recognition(scope, preview, context, intent):
    catalog = CatalogStore(scope.kb_dir, scope.knowledge.identity)
    source = catalog.source(preview.source_id)
    revision = catalog.revision(source.revision_id)
    if preview.request_id is None:
        raise ValueError("Maintenance requires a retained recognition request")
    with retained_input(catalog, revision) as ready:
        return import_recognized_pdf(
            scope,
            ready,
            context,
            catalog,
            revision,
            catalog.unit_for_source(preview.source_id, key="body"),
            operation_id=preview.operation_id,
            previous_request_id=preview.request_id,
            action=preview.action,
            intent_digest=intent,
            expected_source_generation=preview.source_generation,
            expected_unit_generation=preview.unit_generation,
            compile_after=False,
        )
