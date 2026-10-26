"""Original-bound text observations remain relevant even when OCR is disabled."""

import json

from ultrakb.locks import LockCancelled
from ultrakb.storage.blobs import read_bytes
from ultrakb.storage.coordination import storage_stage


def restore_text_counterevidence(store, request_id, owner, pages, figures, *, cancelled):
    if not figures:
        return figures
    found = {i for i, figure in enumerate(figures) if figure.has_text_candidate}
    seen = set()
    with storage_stage(store.root, store.identity, read_only=True) as db:
        store.require_request(db.connection, request_id, owner)
        revision = db.connection.execute(
            "SELECT source_revision_id FROM ukb_recognition_requests WHERE request_id=?",
            (request_id,),
        ).fetchone()[0]
        rows = db.connection.execute(
            "SELECT c.page,c.result_digest FROM ukb_recognition_checkpoints c "
            "JOIN ukb_recognition_requests q ON q.request_id=c.request_id "
            "JOIN ukb_recognition_scopes s ON s.scope_id=q.scope_id "
            "WHERE q.source_revision_id=? AND (s.state!='active' OR s.scope_id=?) "
            "AND NOT EXISTS (SELECT 1 FROM ukb_recognition_request_claims a "
            "JOIN ukb_recognition_scopes claimed ON claimed.scope_id=a.scope_id "
            "WHERE a.request_id=q.request_id AND claimed.state='active' AND a.scope_id!=?) "
            "ORDER BY q.rowid DESC",
            (revision, owner.scope_id, owner.scope_id),
        )
        for page, result_digest in rows:
            if cancelled():
                raise LockCancelled("Recognition was stopped")
            if result_digest in seen:
                continue
            seen.add(result_digest)
            value = json.loads(read_bytes(db, result_digest))
            if not (value.get("page_verified") and value.get("text", "").strip()):
                continue
            for index, figure in enumerate(figures):
                isolated = (
                    value.get("input_scope") == "image"
                    and value.get("input_digest") == figure.image.digest
                )
                entire_page = (
                    figure.entire_body
                    and 1 <= page <= len(pages)
                    and value.get("input_scope") == "page"
                    and value.get("input_digest") == pages[figure.page - 1].image.digest
                )
                if isolated or entire_page:
                    found.add(index)
            if len(found) == len(figures):
                break
    return tuple(
        figure.model_copy(update={"has_text_candidate": True}) if index in found else figure
        for index, figure in enumerate(figures)
    )
