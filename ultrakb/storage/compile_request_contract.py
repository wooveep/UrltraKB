"""Freeze request projection at work creation, independently of delivery acceptance."""

import hashlib
import json

from ultrakb.agent.page_response import PageResponseError

from .coordination import storage_stage

CURRENT_VERSION = 4
_KEY = "request-contract"
_SIGNATURE = hashlib.sha256(b"compile-request-contract-v1").hexdigest()


def create_contract(connection, work_id):
    """Called only by the transaction that inserts a new work identity."""
    connection.execute(
        "INSERT INTO ukb_compile_records VALUES (?, ?, ?, ?)",
        (work_id, _KEY, _SIGNATURE, json.dumps({"version": CURRENT_VERSION}, sort_keys=True)),
    )


def read_contract(root, identity, work_id):
    with storage_stage(root, identity, read_only=True) as db:
        row = db.connection.execute(
            "SELECT request_digest, record_json FROM ukb_compile_records "
            "WHERE work_id=? AND step_key=?",
            (work_id, _KEY),
        ).fetchone()
    if row is None:
        return 3  # Historical work must never be upgraded on reopen, even if empty.
    if row[0] != _SIGNATURE or row[1] != json.dumps({"version": CURRENT_VERSION}, sort_keys=True):
        raise PageResponseError("compile_request_contract_invalid", "Unknown frozen request format")
    return CURRENT_VERSION
