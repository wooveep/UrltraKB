"""Constant-size final checks for one unit's import and publication outcome."""

import json

from .catalog_store import CatalogConflict
from .compile_outcomes import read_outcome
from .deferred_retry_intents import read_deferred_retry
from .diagnostics_store import upsert_deferred_pages
from .pending_store import PendingStore, PendingWork, _current, require_running_work


def claim_identity(identity, work: PendingWork):
    if not isinstance(work, PendingWork) or work.kind != "import" or not work.unit_revision_id:
        raise ValueError("An import publication requires an explicit processing-unit claim")
    return (
        work.intent_id,
        work.attempt_id,
        work.dispatch_id,
        identity.generation,
        work.source_revision_id,
        work.unit_revision_id,
        work.root_import_id,
    )


def capture_import_claim(connection, identity, work: PendingWork):
    claim = claim_identity(identity, work)
    current = PendingStore._job(connection, work.intent_id)
    if current != work or current.status != "started":
        raise CatalogConflict("The import claim changed before publication")
    require_running_work(connection, identity, work)
    attempt = connection.execute(
        "SELECT generation, status FROM ukb_pending_attempts "
        "WHERE attempt_id = ? AND intent_id = ? AND dispatch_id = ?",
        (work.attempt_id, work.intent_id, work.dispatch_id),
    ).fetchone()
    group = connection.execute(
        "SELECT generation, cancelled FROM ukb_import_groups WHERE root_import_id = ?",
        (work.root_import_id,),
    ).fetchone()
    if attempt != (identity.generation, "started") or group != (identity.generation, 0):
        raise CatalogConflict("The import is stopped, cancelled or belongs to another generation")
    _current(connection, work.source_revision_id, work.unit_revision_id)
    return claim


def import_claim(connection, revision_id):
    return connection.execute(
        "SELECT intent_id, attempt_id, dispatch_id, generation, source_revision_id, "
        "unit_revision_id, root_import_id FROM ukb_revision_import WHERE revision_id = ?",
        (revision_id,),
    ).fetchone()


def require_import_claim(connection, identity, revision_id, attempt_id):
    stored = import_claim(connection, revision_id)
    if attempt_id is None:
        if stored is not None:
            raise ValueError("The exact import claim is required by this candidate")
        return
    if stored is None or stored[1] != attempt_id:
        raise ValueError("The candidate belongs to a different import attempt")
    current = PendingStore._job(connection, stored[0])
    if capture_import_claim(connection, identity, current) != stored:
        raise CatalogConflict("The retained import claim no longer matches its target")


def finish_import_claim(connection, revision_id, publication_id):
    if not connection.in_transaction:
        raise ValueError("Import success belongs to the publication transaction")
    claim = import_claim(connection, revision_id)
    if claim is None:
        return
    updated = connection.execute(
        "UPDATE ukb_pending_attempts SET status = 'completed', publication_id = ?, "
        "finished_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
        "WHERE attempt_id = ? AND status = 'started'",
        (publication_id, claim[1]),
    ).rowcount
    if updated != 1:
        raise CatalogConflict("The import attempt is no longer running")
    updated = connection.execute(
        "UPDATE ukb_import_intents SET status = 'completed' "
        "WHERE intent_id = ? AND status = 'started' AND attempt_id = ? AND dispatch_id = ?",
        (claim[0], claim[1], claim[2]),
    ).rowcount
    if updated != 1:
        raise CatalogConflict("The import dispatch is no longer running")
    _publish_deferred_pages(connection, claim, read_outcome(connection, revision_id))


def _publish_deferred_pages(connection, claim, outcome):
    intent_id, _, _, _, _, unit_revision_id, _ = claim
    source_id, unit_id = connection.execute(
        "SELECT u.source_id, u.unit_id FROM ukb_import_units u "
        "JOIN ukb_unit_revisions r ON r.unit_id = u.unit_id WHERE r.unit_revision_id = ?",
        (unit_revision_id,),
    ).fetchone()
    retry = read_deferred_retry(connection, intent_id)
    retried = set(outcome.retried_pages)
    if retry is not None and (not retried or not retried <= set(retry.page_paths)):
        raise CatalogConflict("The publication does not match the selected deferred pages")
    if not retried:
        if not outcome.quality_known and not outcome.deferred_pages:
            return
        connection.execute(
            "UPDATE ukb_deferred_pages SET status = 'resolved', "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE source_id = ? AND unit_id = ? AND status = 'pending' "
            "AND page_path NOT IN (SELECT value FROM json_each(?))",
            (source_id, unit_id, json.dumps(outcome.deferred_pages)),
        )
        if outcome.deferred_pages:
            upsert_deferred_pages(
                connection,
                source_id,
                outcome.deferred_pages,
                unit_id=unit_id,
                unit_revision_id=unit_revision_id,
            )
        return
    deferred = set(outcome.deferred_pages)
    for path in retried:
        status = "pending" if path in deferred else "resolved"
        updated = connection.execute(
            "UPDATE ukb_deferred_pages SET status = ?, attempts = attempts + ?, "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE source_id = ? AND unit_revision_id = ? AND page_path = ? AND status = 'pending'",
            (status, int(status == "pending"), source_id, unit_revision_id, path),
        ).rowcount
        if updated != 1:
            raise CatalogConflict("A deferred page changed before publication")
