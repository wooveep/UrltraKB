"""Local crash reconciliation. It never dispatches work or gives back spent quota."""

import hashlib

from ultrakb.locks import _Lease, file_lock_held
from ultrakb.storage.coordination import storage_stage


def reconcile(store, *, operation_id=None, locked=False):
    with storage_stage(store.root, store.identity, read_only=True) as db:
        rows = db.connection.execute(
            "SELECT scope_id,operation_id FROM ukb_recognition_scopes WHERE state='active'"
            + (" AND operation_id=?" if operation_id else ""),
            (operation_id,) if operation_id else (),
        ).fetchall()
    for scope_id, operation in rows:
        path = (
            store.root
            / ".ultrakb/locks"
            / ("recognition-" + hashlib.sha256(operation.encode()).hexdigest() + ".lock")
        )
        lease = _Lease(path, True)
        if not locked and (file_lock_held(path) or not lease.try_acquire()):
            continue
        try:
            from .controller import has_live_controller

            if has_live_controller(store, scope_id):
                continue
            with storage_stage(store.root, store.identity) as db, db.transaction() as connection:
                connection.execute(
                    "UPDATE ukb_recognition_scopes SET state='interrupted' "
                    "WHERE scope_id=? AND state='active'",
                    (scope_id,),
                )
                connection.execute(
                    "UPDATE ukb_recognition_attempts SET state=CASE WHEN backend='cloud_full' "
                    "THEN 'unknown' ELSE 'interrupted' END WHERE state='dispatch_started' "
                    "AND run_id IN (SELECT run_id FROM ukb_recognition_runs WHERE scope_id=?)",
                    (scope_id,),
                )
                connection.execute(
                    "UPDATE ukb_recognition_cloud_submissions SET state='unknown' "
                    "WHERE state='dispatch_started' AND submission_id IN "
                    "(SELECT attempt_id FROM ukb_recognition_attempts WHERE run_id IN "
                    "(SELECT run_id FROM ukb_recognition_runs WHERE scope_id=?))",
                    (scope_id,),
                )
                connection.execute(
                    "UPDATE ukb_executions SET state='interrupted' WHERE state IN "
                    "('started','stopping') "
                    "AND execution_id IN (SELECT execution_id FROM "
                    "ukb_recognition_runs WHERE scope_id=?)",
                    (scope_id,),
                )
                from .visibility import expose_scope

                expose_scope(connection, scope_id)
        finally:
            if not locked:
                lease.release()


def interrupt_restored(db):
    with db.transaction() as connection:
        connection.execute(
            "UPDATE ukb_recognition_scopes SET state='interrupted' WHERE state='active'"
        )
        connection.execute(
            "UPDATE ukb_recognition_attempts SET state=CASE WHEN backend='cloud_full' "
            "THEN 'unknown' ELSE 'interrupted' END WHERE state='dispatch_started'"
        )
        connection.execute(
            "UPDATE ukb_recognition_cloud_submissions SET state='unknown' WHERE "
            "state='dispatch_started'"
        )
