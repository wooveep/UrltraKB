"""Independently accepted compile work, bound to exact input and model policy."""

import hashlib
import json
from pathlib import Path
from uuid import uuid4

from contextdb.core.json_values import validate_json
from pydantic import TypeAdapter

from ultrakb.agent.page_response import PageResponseError
from ultrakb.compilation_report import report_diagnostic
from ultrakb.source_records import Digest, RecordId
from ultrakb.validation_policy import (
    DEFAULT_VALIDATION_MODE,
    DiagnosticItem,
    PipelineStage,
    ValidationMode,
    ValidationSeverity,
    parse_validation_mode,
)

from .blobs import put_blob, read_bytes, retain_blob
from .coordination import storage_stage
from .database import DatabaseIdentity
from .execution_store import _label, require_active_execution
from .knowledge_store import _path


def _json(value, *, bounded=False):
    validate_json(value)
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if bounded and len(encoded.encode()) > 64 * 1024:
        raise ValueError("Compile metadata exceeds the storage item limit")
    return encoded


def _work_identity(object_id, conditions):
    if not isinstance(object_id, dict) or not isinstance(conditions, dict):
        raise ValueError("Compile work requires explicit object and policy records")
    object_json, conditions_json = (
        _json(object_id, bounded=True),
        _json(conditions, bounded=True),
    )
    # Their combined metadata is one write unit, so bound it together as well.
    if len(object_json.encode()) + len(conditions_json.encode()) > 64 * 1024:
        raise ValueError("Compile work metadata exceeds the storage item limit")
    return (
        object_json,
        conditions_json,
        hashlib.sha256(object_json.encode()).hexdigest(),
        hashlib.sha256(conditions_json.encode()).hexdigest(),
    )


class CompileCheckpointStore:
    def __init__(self, root: Path, identity: DatabaseIdentity):
        self.root, self.identity = root.resolve(), identity

    def for_work(
        self,
        model_budget_id: str,
        *,
        object_id: dict,
        conditions: dict,
        execution_id: str,
        attempt_id: str | None = None,
        policy: ValidationMode | str = DEFAULT_VALIDATION_MODE,
    ):
        TypeAdapter(RecordId).validate_python(model_budget_id)
        object_json, conditions_json, object_digest, conditions_digest = _work_identity(
            object_id, conditions
        )
        with storage_stage(self.root, self.identity) as db, db.transaction() as connection:
            require_active_execution(connection, self.identity, execution_id)
            if connection.execute(
                "SELECT model_budget_id FROM ukb_executions WHERE execution_id = ?", (execution_id,)
            ).fetchone() != (model_budget_id,):
                raise ValueError("Compile work belongs to another model budget")
            created = connection.execute(
                "INSERT INTO ukb_compile_work(work_id, model_budget_id, object_digest, "
                "conditions_digest, object_json, conditions_json) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(model_budget_id, object_digest, conditions_digest) DO NOTHING",
                (
                    uuid4().hex,
                    model_budget_id,
                    object_digest,
                    conditions_digest,
                    object_json,
                    conditions_json,
                ),
            ).rowcount
            row = connection.execute(
                "SELECT work_id, object_json, conditions_json FROM ukb_compile_work "
                "WHERE model_budget_id = ? AND object_digest = ? AND conditions_digest = ?",
                (model_budget_id, object_digest, conditions_digest),
            ).fetchone()
            if row[1:] != (object_json, conditions_json):
                raise ValueError("Compile work metadata failed its content identity")
            if created:
                from .compile_request_contract import create_contract

                create_contract(connection, row[0])
        return CompileWork(
            self.root,
            self.identity,
            row[0],
            model_budget_id,
            object_digest,
            execution_id,
            attempt_id=attempt_id,
            policy=policy,
        )

    def find_work(
        self,
        model_budget_id,
        *,
        object_id,
        conditions,
        execution_id,
        attempt_id: str | None = None,
        policy: ValidationMode | str = DEFAULT_VALIDATION_MODE,
    ):
        """Read an exact work identity without opening a new execution or creating work."""
        TypeAdapter(RecordId).validate_python(model_budget_id)
        TypeAdapter(RecordId).validate_python(execution_id)
        object_json, conditions_json, object_digest, conditions_digest = _work_identity(
            object_id, conditions
        )
        with storage_stage(self.root, self.identity, read_only=True) as db:
            row = db.connection.execute(
                "SELECT work_id, object_json, conditions_json FROM ukb_compile_work "
                "WHERE model_budget_id = ? AND object_digest = ? AND conditions_digest = ?",
                (model_budget_id, object_digest, conditions_digest),
            ).fetchone()
            if row is None:
                return None
            if row[1:] != (object_json, conditions_json):
                raise ValueError("Compile work metadata failed its content identity")
            if db.connection.execute(
                "SELECT model_budget_id FROM ukb_executions WHERE execution_id = ?",
                (execution_id,),
            ).fetchone() != (model_budget_id,):
                raise ValueError("Compile work belongs to another model budget")
            # A restored generation may read accepted historical inputs. Mutations
            # still require a new current-generation execution through _active.
            return CompileWork(
                self.root,
                self.identity,
                row[0],
                model_budget_id,
                object_digest,
                execution_id,
                attempt_id=attempt_id,
                policy=policy,
            )


class CompileWork:
    structured_summary = True
    legacy_summary_format = False
    canonical_drafts = True

    def __init__(
        self,
        root,
        identity,
        work_id,
        model_budget_id,
        object_digest,
        execution_id,
        *,
        attempt_id: str | None = None,
        policy: ValidationMode | str = DEFAULT_VALIDATION_MODE,
    ):
        from .compile_request_contract import read_contract

        self.root, self.identity, self.work_id = root, identity, work_id
        self.model_budget_id, self.object_digest = model_budget_id, object_digest
        self.execution_id = execution_id
        self.attempt_id = attempt_id or execution_id
        self.policy = parse_validation_mode(policy)
        self.request_version = read_contract(root, identity, work_id)

    def _resolve_policy(self, policy: ValidationMode | str | None) -> ValidationMode:
        return parse_validation_mode(policy) if policy is not None else self.policy

    def _active(self, connection):
        require_active_execution(connection, self.identity, self.execution_id)
        self._provenance(connection)

    def _provenance(self, connection):
        if connection.execute(
            "SELECT model_budget_id, generation FROM ukb_executions WHERE execution_id = ?",
            (self.execution_id,),
        ).fetchone() != (self.model_budget_id, self.identity.generation):
            raise ValueError("Compile callback belongs to another execution generation")

    def record_outcome(
        self,
        *,
        quality,
        unfinished,
        quality_known=True,
        deferred_pages=(),
        retried_pages=(),
        diagnostics_count: int = 0,
    ):
        from .compile_outcomes import CompileOutcome

        signature = hashlib.sha256(b"compiler-outcome-v1").hexdigest()
        with storage_stage(self.root, self.identity) as db:
            previous, record = self._record_snapshot(db, "compile-outcome", signature)
            old = CompileOutcome.model_validate(record)
            repairs = db.connection.execute(
                "SELECT DISTINCT CASE WHEN r.step_key = 'plan' THEN 'compile_plan_repaired' "
                "WHEN r.step_key LIKE 'partition:%' THEN 'compile_partition_repaired' "
                "ELSE 'page_response_repaired' END "
                "FROM ukb_compile_records r JOIN ukb_compile_steps s "
                "ON s.work_id = r.work_id AND s.step_key = r.step_key "
                "WHERE r.work_id = ? AND json_extract(r.record_json, '$.repair_used') = 1",
                (self.work_id,),
            ).fetchall()
            retained = old.quality if unfinished or not old.unfinished else ()
            deferred = tuple(dict.fromkeys(deferred_pages))
            use_v2 = bool(deferred or retried_pages or diagnostics_count)
            outcome = CompileOutcome(
                schema_version=2 if use_v2 else 1,
                quality=tuple(dict.fromkeys((*retained, *quality, *(row[0] for row in repairs)))),
                unfinished=tuple(unfinished),
                quality_known=quality_known,
                deferred_pages=deferred,
                retried_pages=tuple(retried_pages),
                partial=bool(deferred),
                diagnostics_count=max(0, int(diagnostics_count)),
            )
            encoded = _json(outcome.model_dump(mode="json"), bounded=True)
            with db.transaction() as connection:
                self._provenance(connection)
                self._write_record(connection, "compile-outcome", signature, previous, encoded)
        return outcome

    def _invalidate_stale_step(self, connection, key: str) -> None:
        connection.execute(
            "DELETE FROM ukb_compile_records WHERE work_id = ? AND step_key = ?",
            (self.work_id, key),
        )
        connection.execute(
            "DELETE FROM ukb_compile_steps WHERE work_id = ? AND step_key = ?",
            (self.work_id, key),
        )
        connection.execute(
            "DELETE FROM ukb_blob_refs WHERE owner_kind = 'compile-step' "
            "AND owner_id = ? AND slot IN (?, ?)",
            (self.work_id, key, "metadata:" + key),
        )

    def _record_snapshot(self, db, key, signature, *, policy: ValidationMode | str | None = None):
        _label(key, limit=4096)
        TypeAdapter(Digest).validate_python(signature)
        mode = self._resolve_policy(policy)
        row = db.connection.execute(
            "SELECT request_digest, record_json FROM ukb_compile_records "
            "WHERE work_id = ? AND step_key = ?",
            (self.work_id, key),
        ).fetchone()
        if row and row[0] != signature:
            if mode is ValidationMode.STRICT:
                raise PageResponseError(
                    "compile_request_changed", "The frozen compile request changed"
                )
            report_diagnostic(
                DiagnosticItem(
                    code="compile_step_cache_invalidated",
                    severity=ValidationSeverity.AUTO_REPAIRED,
                    stage=PipelineStage.COMPILING_PAGES.value,
                    message=f"步骤 {key} 请求指纹变更，已失效旧步骤缓存并重新计算",
                    repair_action=f"invalidate_step_cache:{key}",
                )
            )
            return None, {}
        return (row[1], json.loads(row[1])) if row else (None, {})

    def _record(self, db, key, signature, *, policy: ValidationMode | str | None = None):
        return self._record_snapshot(db, key, signature, policy=policy)[1]

    def _write_record(
        self,
        connection,
        key,
        signature,
        previous,
        encoded,
        *,
        required=True,
        policy: ValidationMode | str | None = None,
    ):
        mode = self._resolve_policy(policy)
        if previous is None:
            if mode is ValidationMode.LENIENT:
                existing = connection.execute(
                    "SELECT request_digest FROM ukb_compile_records "
                    "WHERE work_id = ? AND step_key = ?",
                    (self.work_id, key),
                ).fetchone()
                if existing is not None and existing != (signature,):
                    self._invalidate_stale_step(connection, key)
            changed = connection.execute(
                "INSERT INTO ukb_compile_records VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (self.work_id, key, signature, encoded),
            ).rowcount
        else:
            changed = connection.execute(
                "UPDATE ukb_compile_records SET record_json = ? WHERE work_id = ? "
                "AND step_key = ? AND request_digest = ? AND record_json = ?",
                (encoded, self.work_id, key, signature, previous),
            ).rowcount
        if required and changed != 1:
            raise PageResponseError(
                "compile_checkpoint_changed", "The checkpoint changed before its exact commit"
            )
        return changed == 1

    def _require_record_request(
        self, connection, key, signature, *, policy: ValidationMode | str | None = None
    ):
        mode = self._resolve_policy(policy)
        row = connection.execute(
            "SELECT request_digest FROM ukb_compile_records WHERE work_id = ? AND step_key = ?",
            (self.work_id, key),
        ).fetchone()
        if row is not None and row != (signature,):
            if mode is ValidationMode.STRICT:
                raise PageResponseError(
                    "compile_request_changed", "The frozen compile request changed"
                )
            self._invalidate_stale_step(connection, key)

    def prepare_summary_delivery(self):
        from ultrakb.llm_execution import check_model_stop

        check_model_stop()
        return False  # New work always uses the current versioned compiler protocol.

    def save(
        self,
        key: str,
        request_digest: str,
        result,
        *,
        metadata: dict | None = None,
        reused_response: dict | None = None,
        policy: ValidationMode | str | None = None,
    ):
        _label(key, limit=4096)
        TypeAdapter(Digest).validate_python(request_digest)
        mode = self._resolve_policy(policy)
        payload = _json(result).encode()
        from ultrakb.agent.compile_contract import ACCEPTANCE_VERSION

        metadata_payload = _json(
            {
                "acceptance_version": ACCEPTANCE_VERSION,
                "metadata": metadata or {},
                "reused_response": reused_response,
            },
        ).encode()
        with storage_stage(self.root, self.identity) as db:
            from ultrakb.llm_execution import check_model_stop

            check_model_stop()
            blob = put_blob(db, payload)
            attributes = put_blob(db, metadata_payload)
            encoded_metadata = _json({"metadata_digest": attributes.digest}, bounded=True)
            with db.transaction() as connection:
                self._active(connection)
                check_model_stop()
                self._require_record_request(connection, key, request_digest, policy=mode)
                previous = connection.execute(
                    "SELECT request_digest, result_digest FROM ukb_compile_steps "
                    "WHERE work_id = ? AND step_key = ?",
                    (self.work_id, key),
                ).fetchone()
                if previous:
                    if previous == (request_digest, blob.digest):
                        return
                    if mode is ValidationMode.STRICT:
                        raise PageResponseError(
                            "compile_request_changed", "An accepted compile step is immutable"
                        )
                    self._invalidate_stale_step(connection, key)
                    report_diagnostic(
                        DiagnosticItem(
                            code="compile_step_cache_invalidated",
                            severity=ValidationSeverity.AUTO_REPAIRED,
                            stage=PipelineStage.COMPILING_PAGES.value,
                            message=f"步骤 {key} 请求变更，已覆盖旧缓存并保存新结果",
                            repair_action=f"overwrite_step_cache:{key}",
                        )
                    )
                connection.execute(
                    "INSERT INTO ukb_compile_steps VALUES (?, ?, ?, ?, ?)",
                    (self.work_id, key, request_digest, blob.digest, encoded_metadata),
                )
                retain_blob(connection, "compile-step", self.work_id, key, blob)
                retain_blob(connection, "compile-step", self.work_id, "metadata:" + key, attributes)

    def load(self, key: str, request_digest: str):
        from .recognition_inheritance import inherit_accepted

        inherit_accepted(self, key, request_digest)
        from ultrakb.llm_execution import check_model_stop

        check_model_stop()
        with storage_stage(self.root, self.identity, read_only=True) as db:
            row = db.connection.execute(
                "SELECT result_digest FROM ukb_compile_steps WHERE work_id = ? "
                "AND step_key = ? AND request_digest = ?",
                (self.work_id, key, request_digest),
            ).fetchone()
            return json.loads(read_bytes(db, row[0])) if row else None

    def accepted_plan(self):
        from .recognition_inheritance import inherit_accepted

        inherit_accepted(self, "plan")
        from ultrakb.llm_execution import check_model_stop

        check_model_stop()
        with storage_stage(self.root, self.identity, read_only=True) as db:
            row = db.connection.execute(
                "SELECT request_digest, result_digest FROM ukb_compile_steps "
                "WHERE work_id = ? AND step_key = 'plan'",
                (self.work_id,),
            ).fetchone()
            return (row[0], json.loads(read_bytes(db, row[1]))) if row else None

    def require_request(
        self, key: str, request_digest: str, *, policy: ValidationMode | str | None = None
    ):
        mode = self._resolve_policy(policy)
        with storage_stage(self.root, self.identity, read_only=True) as db:
            self._record(db, key, request_digest, policy=mode)
            row = db.connection.execute(
                "SELECT request_digest FROM ukb_compile_steps WHERE work_id = ? AND step_key = ?",
                (self.work_id, key),
            ).fetchone()
            if row and row[0] != request_digest:
                if mode is ValidationMode.STRICT:
                    raise PageResponseError(
                        "compile_request_changed",
                        "The exact accepted compile input no longer matches",
                    )
                report_diagnostic(
                    DiagnosticItem(
                        code="compile_step_cache_invalidated",
                        severity=ValidationSeverity.AUTO_REPAIRED,
                        stage=PipelineStage.COMPILING_PAGES.value,
                        message=f"步骤 {key} 缓存输入指纹已变化，将按新输入重新计算",
                        repair_action=f"recompute_step:{key}",
                    )
                )

    def bind_page(self, page: str, base_sha256: str, *, page_path: Path | None = None):
        _path(page)
        _label(page, limit=4096)
        TypeAdapter(Digest).validate_python(base_sha256)
        with storage_stage(self.root, self.identity) as db, db.transaction() as connection:
            self._active(connection)
            previous = connection.execute(
                "SELECT base_digest FROM ukb_compile_page_bases WHERE model_budget_id = ? "
                "AND object_digest = ? AND page_path = ?",
                (self.model_budget_id, self.object_digest, page),
            ).fetchone()
            if previous and previous[0] != base_sha256:
                raise PageResponseError(
                    "page_update_stale", "The accepted page update base changed"
                )
            connection.execute(
                "INSERT INTO ukb_compile_page_bases VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (self.model_budget_id, self.object_digest, page, base_sha256),
            )

    def failure_code(self, key, request_digest):
        with storage_stage(self.root, self.identity, read_only=True) as db:
            return self._record(db, key, request_digest).get("failure_code")

    def record_failure(self, key, request_digest, code):
        _label(code)
        with storage_stage(self.root, self.identity) as db:
            previous, record = self._record_snapshot(db, key, request_digest)
            encoded = _json({**record, "failure_code": code}, bounded=True)
            with db.transaction() as connection:
                self._provenance(connection)
                self._write_record(connection, key, request_digest, previous, encoded)

    def _is_quota_exhausted(
        self,
        connection,
        key: str,
        record: dict,
        kind: str,
        *,
        attempt_id: str | None = None,
        policy: ValidationMode | str | None = None,
    ) -> bool:
        mode = self._resolve_policy(policy)
        flag = kind + "_used"
        if not record.get(flag):
            return False
        if mode is ValidationMode.STRICT:
            return True
        current_attempt = attempt_id or self.attempt_id
        attempts = record.get(kind + "_attempts")
        if isinstance(attempts, list):
            return current_attempt in attempts
        # Legacy records without per-attempt tracking: only block if THIS execution
        # already consumed the quota, allowing subsequent user retries cleanly.
        row = connection.execute(
            "SELECT 1 FROM ukb_compile_invocations "
            "WHERE work_id = ? AND step_key = ? AND execution_id = ? AND kind = ? LIMIT 1",
            (self.work_id, key, self.execution_id, kind),
        ).fetchone()
        return row is not None

    def require_generation(
        self,
        key,
        request_digest,
        *,
        attempt_id: str | None = None,
        policy: ValidationMode | str | None = None,
    ):
        mode = self._resolve_policy(policy)
        with storage_stage(self.root, self.identity, read_only=True) as db:
            self._require_current_target(db.connection)
            record = self._record(db, key, request_digest, policy=mode)
            if self._is_quota_exhausted(
                db.connection, key, record, "repair", attempt_id=attempt_id, policy=mode
            ) and not record.get("summary_recovery_authorized"):
                raise PageResponseError(
                    "compile_repair_exhausted", "The retained response repair was already consumed"
                )

    def _invocation(self, connection, key, signature, stage, kind, identity):
        _label(stage, limit=1024)
        connection.execute(
            "INSERT INTO ukb_compile_invocations(invocation_id, work_id, step_key, request_digest, "
            "execution_id, stage, kind) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                identity,
                self.work_id,
                key,
                signature,
                self.execution_id,
                stage.removeprefix("compile."),
                kind,
            ),
        )
        return identity

    def claim_generation(
        self,
        key,
        request_digest,
        *,
        stage,
        attempt_id: str | None = None,
        policy: ValidationMode | str | None = None,
    ):
        from ultrakb.llm_execution import check_model_stop

        mode = self._resolve_policy(policy)
        with storage_stage(self.root, self.identity) as db:
            previous, record = self._record_snapshot(db, key, request_digest, policy=mode)
            if self._is_quota_exhausted(
                db.connection, key, record, "repair", attempt_id=attempt_id, policy=mode
            ) and not record.get("summary_recovery_authorized"):
                raise PageResponseError(
                    "compile_repair_exhausted", "The retained response repair was already consumed"
                )
            invocation = uuid4().hex
            if record.get("summary_recovery_authorized"):
                record = {
                    **record,
                    "summary_recovery_authorized": False,
                    "summary_recovery_used": True,
                }
            encoded = _json({**record, "latest_invocation": invocation}, bounded=True)
            with db.transaction() as connection:
                self._active(connection)
                self._require_current_target(connection)
                check_model_stop()
                self._invocation(connection, key, request_digest, stage, "generation", invocation)
                self._write_record(connection, key, request_digest, previous, encoded, policy=mode)
            return invocation

    def claim_repair(
        self,
        key,
        request_digest,
        *,
        attempt_id: str | None = None,
        policy: ValidationMode | str | None = None,
    ):
        self._claim_once(key, request_digest, "repair", attempt_id=attempt_id, policy=policy)

    def claim_conflict(
        self,
        key,
        request_digest,
        *,
        attempt_id: str | None = None,
        policy: ValidationMode | str | None = None,
    ):
        self._claim_once(key, request_digest, "conflict", attempt_id=attempt_id, policy=policy)

    def _claim_once(
        self,
        key,
        signature,
        kind,
        *,
        attempt_id: str | None = None,
        policy: ValidationMode | str | None = None,
    ):
        from ultrakb.llm_execution import check_model_stop

        mode = self._resolve_policy(policy)
        current_attempt = attempt_id or self.attempt_id
        with storage_stage(self.root, self.identity) as db:
            before, record = self._record_snapshot(db, key, signature, policy=mode)
            flag = kind + "_used"
            attempts_key = kind + "_attempts"
            if self._is_quota_exhausted(
                db.connection, key, record, kind, attempt_id=current_attempt, policy=mode
            ):
                raise PageResponseError(
                    "compile_" + kind + "_exhausted", "The retained allowance was already consumed"
                )
            previous = db.connection.execute(
                "SELECT stage FROM ukb_compile_invocations WHERE work_id = ? AND step_key = ? "
                "ORDER BY sequence DESC LIMIT 1",
                (self.work_id, key),
            ).fetchone()
            invocation = uuid4().hex
            existing_attempts = record.get(attempts_key)
            attempts = list(existing_attempts) if isinstance(existing_attempts, list) else []
            if current_attempt not in attempts:
                attempts.append(current_attempt)
            attempts = attempts[-64:]
            encoded = _json(
                {**record, flag: True, attempts_key: attempts, "latest_invocation": invocation},
                bounded=True,
            )
            with db.transaction() as connection:
                self._active(connection)
                self._require_current_target(connection)
                check_model_stop()
                self._invocation(
                    connection, key, signature, previous[0] if previous else key, kind, invocation
                )
                self._write_record(connection, key, signature, before, encoded, policy=mode)

    def _require_current_target(self, connection):
        from .catalog_store import CatalogConflict
        from .pending_store import _current

        refresh = connection.execute(
            "SELECT json_extract(object_json, '$.catalog_generation') "
            "FROM ukb_compile_work WHERE work_id = ?",
            (self.work_id,),
        ).fetchone()
        if (
            refresh
            and refresh[0] is not None
            and connection.execute(
                "SELECT generation FROM ukb_catalog_state WHERE singleton = 1"
            ).fetchone()
            != refresh
        ):
            raise CatalogConflict("Refresh inputs changed before the next model request")
        row = connection.execute(
            "SELECT p.source_revision_id, r.unit_revision_id FROM ukb_compile_work w "
            "JOIN ukb_unit_revisions r "
            "ON r.unit_revision_id = coalesce(json_extract(w.object_json, '$.unit_revision_id'), "
            "json_extract(w.object_json, '$.index_unit_revision')) "
            "JOIN ukb_processing_versions p ON p.processing_id = r.processing_id "
            "WHERE w.work_id = ?",
            (self.work_id,),
        ).fetchone()
        if row is not None:
            _current(connection, *row)

    def model_work_key(self, stage):
        stage = stage.removeprefix("compile.").removesuffix(" (repair)")
        with storage_stage(self.root, self.identity, read_only=True) as db:
            row = db.connection.execute(
                "SELECT invocation_id FROM ukb_compile_invocations WHERE work_id = ? "
                "AND execution_id = ? AND stage = ? ORDER BY sequence DESC LIMIT 1",
                (self.work_id, self.execution_id, stage),
            ).fetchone()
            return "compile:" + row[0] if row else None

    def retained_response(self, key, request_digest, *, protocol, sections, stage):
        from .compile_deliveries import retained_response

        return retained_response(self, key, request_digest, protocol, sections, stage)

    def record_invalid_response(self, key, request_digest, response, **metadata):
        from .compile_deliveries import capture_response

        return capture_response(self, key, request_digest, response, metadata)

    def record_received_response(self, key, request_digest, response, **metadata):
        return self.record_invalid_response(
            key,
            request_digest,
            response,
            received=True,
            detail="Received; awaiting source validation",
            **metadata,
        )

    def record_delivery_resolution(self, key, request_digest, raw, delivered, resolutions):
        from .compile_deliveries import capture_resolution

        return capture_resolution(self, key, request_digest, raw, delivered, resolutions)
