"""Reuse fixed historical content, retaining actual profile and new page provenance."""

import json

from ultrakb.storage.blobs import Blob, read_bytes, retain_blob
from ultrakb.storage.coordination import storage_stage

from .ocr import GenerationProfile, OcrOutput
from .policy import digest


def content_key(image, profile):
    captured = profile.model_dump(mode="json")
    if profile.backend == "cloud_full":
        # This binds a historical result to the captured request, not a claim
        # about the alias's current deployment. Its observed version stays in
        # the immutable content record, including an explicit unknown (null).
        captured.pop("deployment_version")
    return digest([image.scope, image.digest, captured])


def reuse(runtime, page, image, profile, *, region="page"):
    if not isinstance(profile, GenerationProfile):
        return None
    runtime.check()
    store = runtime.store
    with storage_stage(store.root, store.identity) as db, db.transaction() as connection:
        store.require_request(connection, runtime.request_id, runtime.owner, mutable=True)
        request = connection.execute(
            "SELECT payload_digest FROM ukb_recognition_requests WHERE request_id=?",
            (runtime.request_id,),
        ).fetchone()
        if json.loads(read_bytes(db, request[0]))["action"] in {
            "reprocess_all",
            "resubmit_unknown",
            "collect_assets",
        }:
            return None
        profile_digest = digest(profile.model_dump(mode="json"))
        rows = connection.execute(
            "SELECT result_digest FROM ukb_recognition_results r WHERE cache_key=? "
            "AND (?='cloud_full' OR profile_digest=?) "
            "AND (EXISTS (SELECT 1 FROM ukb_blob_refs public "
            "WHERE public.owner_kind='recognition-public-result' "
            "AND public.owner_id=r.result_digest AND public.slot='content' "
            "AND public.digest=r.result_digest) OR (NOT EXISTS "
            "(SELECT 1 FROM ukb_recognition_checkpoints c JOIN ukb_recognition_requests q "
            "ON q.request_id=c.request_id JOIN ukb_recognition_scopes s ON s.scope_id=q.scope_id "
            "WHERE c.result_digest=r.result_digest AND s.state='active' AND s.scope_id!=?) "
            "AND NOT EXISTS (SELECT 1 FROM ukb_recognition_checkpoints c "
            "JOIN ukb_recognition_request_claims a ON a.request_id=c.request_id "
            "JOIN ukb_recognition_scopes s ON s.scope_id=a.scope_id "
            "WHERE c.result_digest=r.result_digest AND a.baseline_manifest_digest IS NULL "
            "AND s.state='active' AND s.scope_id!=?) "
            ")) "
            "ORDER BY r.rowid DESC LIMIT 32",
            (
                content_key(image, profile),
                profile.backend,
                profile_digest,
                runtime.owner.scope_id,
                runtime.owner.scope_id,
            ),
        ).fetchall()
        for (result,) in rows:
            value = json.loads(read_bytes(db, result))
            if not (
                value.get("body_verified")
                and value.get("page_verified")
                and not value.get("structural_gaps")
                and value.get("text", "").strip()
            ):
                continue
            for asset in (value["raw"], *value["assets"]):
                retain_blob(
                    connection,
                    "recognition-request",
                    runtime.request_id,
                    "asset:" + asset["digest"],
                    Blob(asset["digest"], asset["byte_count"]),
                )
                connection.execute(
                    "INSERT INTO ukb_recognition_assets VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    (runtime.request_id, asset["digest"], asset["media_type"], asset["byte_count"]),
                )
            runtime._checkpoint(connection, page.page, region, result)
            connection.execute(
                "INSERT INTO ukb_recognition_reuses VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (runtime.request_id, page.page, region, result),
            )
            output = OcrOutput(
                text=value["text"],
                raw=read_bytes(db, value["raw"]["digest"]),
                profile=GenerationProfile.model_validate_json(json.dumps(value["profile"])),
                lines=tuple(value["lines"]),
                archive_status=value["archive_status"],
                body_verified=True,
                page_verified=True,
                format=value["format"],
                content_format=value.get("content_format", "literal"),
            )
            return result, value, output
    return None
