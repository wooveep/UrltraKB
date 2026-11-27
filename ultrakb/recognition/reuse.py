"""Reuse verified fixed evidence without changing historical results or page identity."""

import json

from ultrakb.storage.blobs import read_bytes
from ultrakb.storage.coordination import storage_stage


def _legacy_vlm_verified(db, value):
    profile = value.get("profile") or {}
    if profile.get("engine") != "vlm_ocr":
        return True

    from ultrakb.parsing.external_providers import VLM_OCR_POLICY, decode_vlm_response

    if profile.get("parameters", {}).get("adapter") == VLM_OCR_POLICY:
        return bool(value.get("body_verified")) and not value.get("candidate_reason")
    capture = value.get("raw", {}).get("digest")
    if not capture:
        return False
    response = decode_vlm_response(read_bytes(db, capture))
    return response.problem is None and response.text == value.get("text", "").strip()


def unverified_vlm_locations(db, frozen):
    return {
        (e.page, e.region)
        for e in frozen.evidence
        if e.kind == "ocr_transcription"
        and e.result_digest
        and not _legacy_vlm_verified(db, json.loads(read_bytes(db, e.result_digest)))
    }


def reuse_previous(store, request_id, owner, previous_id, revision_id, pages, evidence, gaps):
    try:
        previous = store.read(previous_id)
    except KeyError:
        evidence, gaps = reuse_checkpoints(
            store, request_id, owner, pages, evidence, gaps, previous_id=previous_id
        )
        return evidence, gaps
    if previous.source_revision_id != revision_id:
        raise ValueError("Completion must use the same retained original revision")
    if [p.image.digest for p in previous.pages] != [p.image.digest for p in pages]:
        raise ValueError("Completion requires identical original page inputs")
    with storage_stage(store.root, store.identity, read_only=True) as db:
        unverified = unverified_vlm_locations(db, previous)
    retained = [
        e
        for e in previous.evidence
        if e.kind == "ocr_transcription"
        and e.region == "page"
        and (e.page, e.region) not in unverified
        and not any(
            g.page == e.page
            and g.region == e.region
            and g.kind == "body"
            and g.required
            and g.status != "not_required"
            for g in previous.gaps
        )
        and not any(native.page == e.page for native in evidence)
    ]
    completed = {e.page for e in retained}
    for asset in previous.assets:
        store.asset(
            request_id,
            store.read_asset(previous_id, asset.digest),
            asset.media_type,
            owner,
        )
    return (
        tuple(sorted((*evidence, *retained), key=lambda e: e.page)),
        tuple(g for g in gaps if not (g.page in completed and g.kind == "body")),
    )


def reuse_checkpoints(
    store, request_id, owner, pages, evidence, gaps, *, previous_id=None, include_candidates=False
):
    from .models import Evidence
    from .policy import digest

    source_id = previous_id or request_id
    with storage_stage(store.root, store.identity, read_only=True) as db:
        row = db.connection.execute(
            "SELECT source_revision_id,s.state FROM ukb_recognition_requests r "
            "JOIN ukb_recognition_scopes s ON s.scope_id=r.scope_id WHERE request_id=?",
            (source_id,),
        ).fetchone()
        target = db.connection.execute(
            "SELECT source_revision_id FROM ukb_recognition_requests WHERE request_id=?",
            (request_id,),
        ).fetchone()
        if row is None or row[0] != target[0] or previous_id and row[1] == "active":
            raise ValueError("Checkpoint completion requires the same closed original revision")
        rows = db.connection.execute(
            "SELECT page,result_digest FROM ukb_recognition_checkpoints WHERE "
            "request_id=? AND region='page'",
            (source_id,),
        ).fetchall()
        values = []
        for page, result in rows:
            value = json.loads(read_bytes(db, result))
            if _legacy_vlm_verified(db, value):
                values.append((page, result, value))
        assets = db.connection.execute(
            "SELECT digest,media_type FROM ukb_recognition_assets WHERE request_id=?",
            (source_id,),
        ).fetchall()
        payloads = [(read_bytes(db, key), media) for key, media in assets] if previous_id else []
    selected = list(evidence)
    completed = set()
    for page, result, value in values:
        if not (
            1 <= page <= len(pages)
            and value.get("input_digest") == pages[page - 1].image.digest
            and (
                include_candidates
                or value.get("body_verified")
                and not value.get("structural_gaps")
            )
            and value.get("page_verified", False)
            and value.get("text", "").strip()
        ):
            continue
        if value.get("body_verified") and not value.get("structural_gaps"):
            completed.add(page)
        if not any(e.page == page and e.kind != "visual_description" for e in selected):
            selected.append(
                Evidence(
                    evidence_id=digest([page, "ocr_transcription", result]),
                    page=page,
                    kind="ocr_transcription",
                    text=value["text"],
                    text_format=value.get("content_format", "literal"),
                    result_digest=result,
                )
            )
    for payload, media in payloads:
        store.asset(request_id, payload, media, owner)
    return (
        tuple(sorted(selected, key=lambda e: e.page)),
        tuple(g for g in gaps if not (g.page in completed and g.kind == "body")),
    )
