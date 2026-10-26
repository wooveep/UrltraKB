"""Independent image descriptions through the shared, accounted completion executor."""

import base64
import json

from ultrakb.llm_execution import ModelRequest
from ultrakb.storage.blobs import Blob, put_blob, read_bytes, retain_blob
from ultrakb.storage.coordination import storage_stage
from ultrakb.storage.model_usage import StoredModelUsage

from .models import Evidence, RecognitionGap, VisualDescription
from .policy import digest

VISION_POLICY = "isolated-visible-observation-v1"
PROMPT = (
    "Describe only objects, visible labels and relations inside the supplied image. "
    "The accompanying transcription is from inside this image only. Do not infer a document's "
    "subject, intent or external context. Return JSON with description (concrete observations), "
    "objects (array), relations (array), contains_text (yes/no/uncertain), uncertainties (array). "
    "Do not invent source identifiers, coordinates, scores, or missing labels."
)


class VisionDescriber:
    def __init__(self, executor, *, max_calls=16, max_output_tokens=1024):
        self.executor = executor
        self.max_calls, self.max_output_tokens = max_calls, max_output_tokens

    def describe(self, pixels, transcription):
        result = self.executor.complete(
            "vision",
            ModelRequest(
                [
                    {"role": "system", "content": PROMPT},
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": "Image-internal transcription:\n" + transcription,
                            },
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": "data:image/png;base64,"
                                    + base64.b64encode(pixels).decode(),
                                },
                            },
                        ],
                    },
                ],
                operation="vision",
                stage="figure_description",
                prompt_version=VISION_POLICY,
                generation_options={
                    "max_tokens": self.max_output_tokens,
                    "response_format": {"type": "json_object"},
                },
            ),
        )
        if result.finish_reason != "stop":
            raise ValueError("Visual description did not complete normally")
        return VisualDescription.model_validate_json(result.text), result.request_id


def describe_figures(store, request_id, owner, runtime, figures, evidence, gaps, describer):
    from .runtime import RecognitionLimitReached

    selected, remaining, completed = list(evidence), list(gaps), []
    usage = StoredModelUsage(store.root, store.identity, runtime.execution)
    try:
        with usage.activate(), describer.executor.activate():
            for index, figure in enumerate(figures):
                try:
                    runtime.check()
                except RecognitionLimitReached:
                    completed.extend(figures[index:])
                    remaining.extend(
                        RecognitionGap(
                            page=pending.page,
                            region=f"figure:{pending.ordinal}",
                            kind="description",
                            status="not_attempted",
                            required=False,
                            reason="The captured deadline ended before optional image description",
                        )
                        for pending in figures[index:]
                    )
                    break
                profile = describer.executor.bindings.public_identity({"vision"})
                key = digest(
                    [
                        VISION_POLICY,
                        figure.image.digest,
                        figure.transcription,
                        profile,
                        describer.max_output_tokens,
                    ]
                )
                cached = _cached(store, key, owner)
                try:
                    if cached is not None:
                        content_digest, description, receipt = cached
                    else:
                        _admit_vision(store, runtime, describer)
                        pixels = store.read_input(request_id, figure.image.digest, owner)
                        description, receipt = describer.describe(pixels, figure.transcription)
                        runtime.check()
                        content_digest = _retain(
                            store, runtime, figure, description, receipt, key, profile
                        )
                    figure = figure.model_copy(
                        update={
                            "description": description,
                            "description_result": content_digest,
                            "receipt_id": receipt,
                            "status": "success",
                        }
                    )
                    selected.append(
                        Evidence(
                            evidence_id=digest([figure.page, figure.ordinal, content_digest]),
                            page=figure.page,
                            region=f"figure:{figure.ordinal}",
                            kind="visual_description",
                            text=description.description,
                            precision="region" if figure.bbox is not None else "page",
                            bbox=figure.bbox,
                            result_digest=content_digest,
                            uncertainty=description.uncertainties,
                        )
                    )
                    wordless = (
                        description.contains_text == "no"
                        and not figure.has_text_candidate
                        and not figure.transcription.strip()
                    )
                    if wordless:
                        region = f"figure:{figure.ordinal}"
                        remaining = [
                            g
                            for g in remaining
                            if not (
                                g.page == figure.page and g.region == region and g.kind == "body"
                            )
                        ]
                        remaining.append(
                            RecognitionGap(
                                page=figure.page,
                                region=region,
                                status="not_required",
                                required=False,
                                reason="A concrete isolated observation verified a wordless image",
                                basis="verified_wordless_figure",
                            )
                        )
                    if figure.entire_body and wordless:
                        remaining = [
                            g for g in remaining if not (g.page == figure.page and g.kind == "body")
                        ]
                        remaining.append(
                            RecognitionGap(
                                page=figure.page,
                                status="not_required",
                                required=False,
                                reason="A wordless observation covers all nonblank page content",
                                basis="verified_wordless_figure",
                            )
                        )
                except Exception as error:
                    from ultrakb.locks import LockCancelled

                    if isinstance(error, LockCancelled):
                        raise
                    figure = figure.model_copy(update={"status": "failed"})
                    remaining.append(
                        RecognitionGap(
                            page=figure.page,
                            region=f"figure:{figure.ordinal}",
                            kind="description",
                            status="failed",
                            required=False,
                            reason="Image understanding produced no verified concrete observation",
                        )
                    )
                completed.append(figure)
    finally:
        usage.close()
    return tuple(completed), tuple(selected), tuple(remaining)


def _admit_vision(store, runtime, describer):
    from .runtime import RecognitionLimitReached

    with storage_stage(store.root, store.identity) as db, db.transaction() as connection:
        store.require_request(connection, runtime.request_id, runtime.owner)
        profile = digest(
            [describer.executor.bindings.public_identity({"vision"}), describer.max_calls]
        )
        existing = connection.execute(
            "SELECT policy_digest FROM ukb_recognition_vision_quotas WHERE model_budget_id=?",
            (runtime.execution.model_budget_id,),
        ).fetchone()
        if existing and existing != (profile,):
            raise ValueError("The round captured another vision allowance/profile")
        connection.execute(
            "INSERT INTO ukb_recognition_vision_quotas VALUES (?, ?, ?, 0) "
            "ON CONFLICT(model_budget_id) DO NOTHING",
            (runtime.execution.model_budget_id, profile, describer.max_calls),
        )
        if not connection.execute(
            "SELECT 1 FROM ukb_recognition_vision_quotas "
            "WHERE model_budget_id=? AND used<max_calls",
            (runtime.execution.model_budget_id,),
        ).fetchone():
            raise RecognitionLimitReached("The captured vision quota is exhausted")


def _cached(store, key, owner):
    from .store import require_owner

    with storage_stage(store.root, store.identity, read_only=True) as db:
        require_owner(db.connection, store.identity, owner)
        row = db.connection.execute(
            "SELECT result_digest FROM ukb_recognition_results r WHERE cache_key=? "
            "AND (EXISTS (SELECT 1 FROM ukb_blob_refs public "
            "WHERE public.owner_kind='recognition-public-result' "
            "AND public.owner_id=r.result_digest AND public.slot='content' "
            "AND public.digest=r.result_digest) OR "
            "NOT EXISTS (SELECT 1 FROM ukb_blob_refs b JOIN ukb_recognition_scopes s "
            "ON s.scope_id=b.owner_id WHERE b.owner_kind='recognition-visual-scope' "
            "AND b.digest=r.result_digest AND s.state='active' AND s.scope_id!=?)) "
            "ORDER BY result_digest LIMIT 1",
            (key, owner.scope_id),
        ).fetchone()
        if row is None:
            return None
        value = json.loads(read_bytes(db, row[0]))
        return (
            row[0],
            VisualDescription.model_validate_json(json.dumps(value["description"])),
            value["receipt_id"],
        )


def _retain(store, runtime, figure, description, receipt, key, profile):
    payload = json.dumps(
        {
            "kind": "visual_description",
            "description": description.model_dump(mode="json"),
            "receipt_id": receipt,
            "input_digest": figure.image.digest,
            "transcription_digest": digest(figure.transcription),
            "profile": profile,
            "model_budget_id": runtime.execution.model_budget_id,
        },
        ensure_ascii=False,
        sort_keys=True,
    ).encode()
    with storage_stage(store.root, store.identity) as db:
        content = put_blob(db, payload)
        with db.transaction() as connection:
            store.require_request(connection, runtime.request_id, runtime.owner, mutable=True)
            connection.execute(
                "INSERT INTO ukb_recognition_results VALUES (?, ?, 'image', ?) "
                "ON CONFLICT(result_digest) DO NOTHING",
                (content.digest, key, digest(profile)),
            )
            retain_blob(connection, "recognition-result", content.digest, "content", content)
            retain_blob(
                connection,
                "recognition-visual-scope",
                runtime.owner.scope_id,
                content.digest,
                content,
            )
            retain_blob(
                connection,
                "recognition-result",
                content.digest,
                "input",
                Blob(figure.image.digest, figure.image.byte_count),
            )
    return content.digest
