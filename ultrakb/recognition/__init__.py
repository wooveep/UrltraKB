"""PDF recognition's public interface; adapters and suppliers stay private."""

from ultrakb.lifecycle import read_lifecycle
from ultrakb.storage.catalog_store import CatalogStore

from .models import FrozenRecognition, PreparedRecognition, RecognitionSettings
from .policy import determine_gate, digest, project_result
from .store import RecognitionBusy, RecognitionStore, request_payload

__all__ = [
    "prepare_pdf",
    "project_result",
    "read_result",
    "RecognitionSettings",
    "FrozenRecognition",
    "PreparedRecognition",
    "RecognitionBusy",
]


def prepare_pdf(
    root,
    identity,
    source_revision_id,
    *,
    operation_id,
    settings=None,
    owner=None,
    ocr=None,
    execution=None,
    cancelled=lambda: False,
    permission="allowed",
    previous_request_id=None,
    vision=None,
    action=None,
    intent_digest=None,
    expected_source_generation=None,
    expected_unit_generation=None,
    approved_vlm_attempts=(),
):
    """Fix an admitted PDF's recognition input and close this attempt's content.

    No processing target is allocated here. The application owns retention,
    indexing, compilation and publication after this result has been frozen.
    """
    settings = settings or RecognitionSettings()
    store = RecognitionStore(root, identity)
    payload = request_payload(
        source_revision_id,
        settings,
        action or ("continue_gaps" if previous_request_id else "recognize"),
        previous_request_id,
        intent_digest,
        approved_vlm_attempts,
    )
    with read_lifecycle(root, database_identity=identity):
        existing = store.existing(operation_id, payload)
        if existing is not None and existing[1] is not None:
            if owner is not None:
                from .claims import claim_existing
                from .runtime import RecognitionRuntime

                claim_existing(store, existing[0], owner)
                runtime = RecognitionRuntime(
                    store, owner, existing[0], settings, execution=execution, cancelled=cancelled
                )
                runtime.check()
            frozen = store.read(existing[0], owner=owner)
            return PreparedRecognition(
                request_id=frozen.request_id, manifest_digest=existing[1], gate=frozen.gate
            )
        if owner is None:
            with store.scope(operation_id) as active:
                return _prepare(
                    store,
                    source_revision_id,
                    operation_id,
                    settings,
                    payload,
                    active,
                    ocr=ocr,
                    execution=execution,
                    cancelled=cancelled,
                    permission=permission,
                    previous_request_id=previous_request_id,
                    vision=vision,
                    expected_source_generation=expected_source_generation,
                    expected_unit_generation=expected_unit_generation,
                )
        return _prepare(
            store,
            source_revision_id,
            operation_id,
            settings,
            payload,
            owner,
            ocr=ocr,
            execution=execution,
            cancelled=cancelled,
            permission=permission,
            previous_request_id=previous_request_id,
            vision=vision,
            expected_source_generation=expected_source_generation,
            expected_unit_generation=expected_unit_generation,
        )


def _prepare(
    store,
    revision_id,
    operation_id,
    settings,
    payload,
    owner,
    *,
    ocr,
    execution,
    cancelled,
    permission,
    previous_request_id,
    vision,
    expected_source_generation,
    expected_unit_generation,
):
    from .analysis import analyze
    from .figures import isolate_figures
    from .models import RecognitionGap
    from .runtime import RecognitionRuntime

    catalog = CatalogStore(store.root, store.identity)
    revision = catalog.revision(revision_id)
    original = next(file for file in revision.files if file.kind == "main")
    if not original.path.lower().endswith(".pdf"):
        raise ValueError("Recognition is restricted to original source_format=pdf")
    existing = store.existing(operation_id, payload)
    if existing is not None:
        from .claims import claim_existing

        claim_existing(store, existing[0], owner)
    request_id = (
        existing[0]
        if existing
        else store.request(
            operation_id,
            revision_id,
            payload,
            owner,
            expected_source_generation=expected_source_generation,
            expected_unit_generation=expected_unit_generation,
        )
    )
    enabled_ocr = settings.ocr == "auto" and ocr is not None and permission == "allowed"
    enabled_vision = settings.vision and vision is not None and permission == "allowed"
    runtime = RecognitionRuntime(
        store,
        owner,
        request_id,
        settings,
        execution=execution,
        cancelled=cancelled,
        executor=vision.executor if enabled_vision else None,
    )
    original_bytes = catalog.read_original(revision_id)
    pages, evidence, gaps, classification = analyze(
        original_bytes,
        store,
        request_id,
        settings,
        owner,
        check_stop=runtime.check,
    )
    from .reuse import reuse_checkpoints

    evidence, gaps = reuse_checkpoints(store, request_id, owner, pages, evidence, gaps)
    maintenance = __import__("json").loads(payload)["action"]
    if previous_request_id is not None and maintenance != "collect_assets":
        from .reuse import reuse_previous

        evidence, gaps = reuse_previous(
            store,
            request_id,
            owner,
            previous_request_id,
            revision_id,
            pages,
            evidence,
            gaps,
        )
    figures = isolate_figures(
        original_bytes, store, request_id, owner, settings, check_stop=runtime.check
    )
    for figure in figures:
        gaps = (
            *gaps,
            RecognitionGap(
                page=figure.page,
                region=f"figure:{figure.ordinal}",
                required=True,
                status="not_attempted",
                reason="Image-internal text or positive wordless evidence is pending",
            ),
        )
    if maintenance == "reparse_local" and previous_request_id is not None:
        evidence, gaps = reuse_checkpoints(
            store,
            request_id,
            owner,
            pages,
            evidence,
            gaps,
            previous_id=previous_request_id,
            include_candidates=True,
        )
    if enabled_ocr:
        from .body import recognize_body

        evidence, gaps, _ = recognize_body(
            store,
            request_id,
            owner,
            settings,
            pages,
            evidence,
            gaps,
            ocr,
            runtime=runtime,
        )
    if enabled_ocr:
        from .image_text import recognize_image_text

        figures, evidence, gaps = recognize_image_text(
            store, request_id, owner, runtime, figures, evidence, gaps, ocr
        )
    from .counterevidence import restore_text_counterevidence

    figures = restore_text_counterevidence(
        store, request_id, owner, pages, figures, cancelled=cancelled
    )
    if enabled_vision:
        from .vision import describe_figures

        figures, evidence, gaps = describe_figures(
            store,
            request_id,
            owner,
            runtime,
            figures,
            evidence,
            gaps,
            vision,
        )
    from .runtime import RecognitionLimitReached

    try:
        runtime.check()
    except RecognitionLimitReached:
        # The retained subset remains readable; expiry never authorizes downstream work.
        pass
    frozen = FrozenRecognition(
        request_id=request_id,
        source_revision_id=revision_id,
        original_digest=original.digest,
        policy_digest=digest(["pdf-recognition-v1", settings.model_dump(mode="json")]),
        classification=classification,
        pages=pages,
        evidence=evidence,
        gaps=gaps,
        gate=determine_gate(classification, evidence, gaps),
        assets=store.assets(request_id, owner),
        figures=figures,
    )
    return store.freeze(frozen, owner)


def read_result(root, identity, request_id, *, owner=None):
    """Read only locally retained, fixed evidence; never install or call a provider."""
    return RecognitionStore(root, identity).read(request_id, owner=owner)
