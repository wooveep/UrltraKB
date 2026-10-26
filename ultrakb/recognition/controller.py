"""An OS-owned controller spans execution admission through final cleanup."""

import hashlib
from contextlib import contextmanager

from ultrakb.locks import _Lease, file_lock_held
from ultrakb.storage.coordination import storage_stage


def _path(root, operation_id):
    return (
        root
        / ".ultrakb/locks"
        / ("recognition-controller-" + hashlib.sha256(operation_id.encode()).hexdigest() + ".lock")
    )


@contextmanager
def user_round_controller(root, identity, operation_id, *, enabled):
    if not enabled:
        yield
        return
    if not operation_id:
        raise ValueError("A user round controller requires its fixed operation")
    from .store import RecognitionBusy

    path = _path(root, operation_id)
    lease = _Lease(path, True)
    if file_lock_held(path) or not lease.try_acquire():
        raise RecognitionBusy("The user round still has an active controller")
    try:
        # A free OS lease proves the previous controller ended, including death
        # before a request/scope exists or after that scope already closed.
        with storage_stage(root, identity) as db, db.transaction() as connection:
            connection.execute(
                "UPDATE ukb_executions SET state='interrupted',ended_at=NULL,duration_seconds=NULL "
                "WHERE generation=? AND state IN ('started','stopping') AND execution_id IN "
                "(SELECT execution_id FROM ukb_recognition_round_executions WHERE operation_id=?)",
                (identity.generation, operation_id),
            )
        yield
    finally:
        lease.release()


def has_live_controller(store, scope_id):
    """Scope recovery must also respect a controller still finishing cleanup."""
    with storage_stage(store.root, store.identity, read_only=True) as db:
        operations = db.connection.execute(
            "SELECT DISTINCT r.operation_id FROM ukb_recognition_round_executions r "
            "JOIN ukb_executions e ON e.execution_id=r.execution_id "
            "WHERE e.state IN ('started','stopping') AND e.execution_id IN "
            "(SELECT execution_id FROM ukb_recognition_runs WHERE scope_id=? UNION "
            "SELECT execution_id FROM ukb_recognition_action_executions WHERE scope_id=?)",
            (scope_id, scope_id),
        ).fetchall()
    for (operation_id,) in operations:
        path = _path(store.root, operation_id)
        lease = _Lease(path, True)
        if file_lock_held(path) or not lease.try_acquire():
            return True
        lease.release()
    return False
