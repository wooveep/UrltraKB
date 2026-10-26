"""OCR admission shares native executions and their deadline; unknown sends cost quota."""

import json
import time
from uuid import uuid4

from ultrakb.locks import LockCancelled
from ultrakb.storage.blobs import Blob, put_blob, retain_blob
from ultrakb.storage.coordination import storage_stage
from ultrakb.storage.execution_store import ExecutionStore, require_active_execution

from .ocr import OcrAttempt
from .policy import digest


class RecognitionLimitReached(RuntimeError):
    """An OCR sublimit prevents another dispatch without changing body evidence."""


class RecognitionRuntime:
    def __init__(
        self,
        store,
        owner,
        request_id,
        settings,
        *,
        execution=None,
        cancelled=lambda: False,
        executor=None,
    ):
        self.store, self.owner, self.request_id, self.settings = store, owner, request_id, settings
        self.cancelled = cancelled
        self.executions = ExecutionStore(store.root, store.identity)
        self.owns_execution = execution is None
        self.execution = execution or self.executions.begin(
            "model_task",
            fingerprint=executor.fingerprint
            if executor
            else digest(["recognition", settings.model_dump(mode="json")]),
            max_calls=executor.policy.max_calls if executor else None,
            deadline_at=time.time() + settings.max_seconds,
            budget_route="new_user_round",
            operation_id="recognition:" + owner.scope_id,
            action="recognize",
        )
        self.run_id = uuid4().hex
        with storage_stage(store.root, store.identity) as db:
            with db.transaction() as connection:
                store.require_request(connection, request_id, owner, require_execution=False)
                require_active_execution(connection, store.identity, self.execution.execution_id)
                budget = self.executions_budget(connection)
                deadline = min(time.time() + settings.max_seconds, budget[0] or float("inf"))
                policy = digest(settings.model_dump(mode="json"))
                previous = connection.execute(
                    "SELECT policy_digest,deadline_at FROM ukb_recognition_quotas "
                    "WHERE model_budget_id=?",
                    (self.execution.model_budget_id,),
                ).fetchone()
                if previous is not None and previous[0] != policy:
                    raise ValueError("The round already captured a different OCR policy")
                self.deadline = previous[1] if previous else deadline
                connection.execute(
                    "INSERT INTO ukb_recognition_quotas VALUES (?, ?, ?, ?, 0) "
                    "ON CONFLICT(model_budget_id) DO NOTHING",
                    (self.execution.model_budget_id, policy, self.deadline, settings.max_ocr_calls),
                )
                connection.execute(
                    "INSERT INTO ukb_recognition_runs VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        self.run_id,
                        request_id,
                        self.execution.execution_id,
                        self.execution.model_budget_id,
                        owner.scope_id,
                        store.identity.generation,
                        int(self.owns_execution),
                    ),
                )
        self.monotonic_deadline = time.monotonic() + max(0, self.deadline - time.time())
        if executor is not None:
            from dataclasses import replace

            deadline = min(executor.policy.deadline or float("inf"), self.monotonic_deadline)
            executor.policy = replace(executor.policy, deadline=deadline)
            executor.budget.policy = executor.policy

    def executions_budget(self, connection):
        return connection.execute(
            "SELECT deadline_at FROM ukb_model_budgets WHERE model_budget_id=?",
            (self.execution.model_budget_id,),
        ).fetchone()

    def remaining_seconds(self):
        return max(
            0.0, min(self.deadline - time.time(), self.monotonic_deadline - time.monotonic())
        )

    def check(self):
        if self.cancelled():
            raise LockCancelled("Recognition was stopped")
        if self.remaining_seconds() <= 0:
            raise RecognitionLimitReached("The captured recognition deadline expired")
        with storage_stage(self.store.root, self.store.identity, read_only=True) as db:
            self.store.require_request(db.connection, self.request_id, self.owner)
            require_active_execution(
                db.connection, self.store.identity, self.execution.execution_id
            )

    def admit(self, page, *, dispatch=True, region="page"):
        self.check()
        attempt_id = uuid4().hex
        with (
            storage_stage(self.store.root, self.store.identity) as db,
            db.transaction() as connection,
        ):
            self.store.require_request(connection, self.request_id, self.owner)
            require_active_execution(connection, self.store.identity, self.execution.execution_id)
            reserved = (
                connection.execute(
                    "UPDATE ukb_recognition_quotas SET used=used+1 WHERE model_budget_id=? "
                    "AND used<max_calls AND deadline_at>unixepoch('subsec')",
                    (self.execution.model_budget_id,),
                ).rowcount
                if dispatch
                else 1
            )
            if reserved != 1:
                raise RecognitionLimitReached("The persisted OCR dispatch quota is exhausted")
            connection.execute(
                "INSERT INTO ukb_recognition_attempts VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                (
                    attempt_id,
                    self.run_id,
                    self.request_id,
                    page.page,
                    page.image.digest,
                    self.settings.route,
                    "dispatch_started" if dispatch else "job_known",
                ),
            )
        return OcrAttempt(attempt_id, self.request_id, page.page, self, region)

    def retain(self, page, image, output, attempt):
        self.check()
        if len(output.raw) > self.settings.max_output_bytes:
            raise RecognitionLimitReached("OCR response exceeds the captured byte limit")
        raw = self.store.asset(self.request_id, output.raw, "application/octet-stream", self.owner)
        artifacts = []
        for path, payload, media in output.assets:
            if len(payload) > self.settings.max_output_bytes:
                raise RecognitionLimitReached("OCR artifact exceeds its captured byte limit")
            artifact = self.store.asset(self.request_id, payload, media, self.owner)
            artifacts.append({"field_path": path, **artifact.model_dump(mode="json")})
        value = {
            "text": output.text,
            "lines": output.lines,
            "profile": output.profile.model_dump(mode="json"),
            "raw": raw.model_dump(mode="json"),
            "body_verified": output.body_verified,
            "page_verified": output.page_verified,
            "structural_gaps": output.structural_gaps,
            "archive_status": output.archive_status,
            "format": output.format,
            "content_format": output.content_format,
            "input_digest": image.digest,
            "input_scope": image.scope,
            "assets": artifacts,
        }
        payload = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
        with storage_stage(self.store.root, self.store.identity) as db:
            content = put_blob(db, payload)
            with db.transaction() as connection:
                self.store.require_request(connection, self.request_id, self.owner)
                require_active_execution(
                    connection, self.store.identity, self.execution.execution_id
                )
                from .content_cache import content_key

                key = content_key(image, output.profile)
                connection.execute(
                    "INSERT INTO ukb_recognition_results VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(result_digest) DO NOTHING",
                    (content.digest, key, image.scope, digest(value["profile"])),
                )
                for slot, blob in (
                    ("content", content),
                    ("capture", Blob(raw.digest, raw.byte_count)),
                    ("input", Blob(page.image.digest, page.image.byte_count)),
                ):
                    retain_blob(connection, "recognition-result", content.digest, slot, blob)
                for ordinal, artifact in enumerate(artifacts):
                    retain_blob(
                        connection,
                        "recognition-result",
                        content.digest,
                        f"artifact:{ordinal}",
                        Blob(artifact["digest"], artifact["byte_count"]),
                    )
                self._checkpoint(connection, page.page, attempt.region, content.digest)
                connection.execute(
                    "UPDATE ukb_recognition_attempts SET state='verified', result_digest=? "
                    "WHERE attempt_id=? AND state IN ('dispatch_started','job_known','candidate')",
                    (content.digest, attempt.attempt_id),
                )
        return content.digest, value

    def _checkpoint(self, connection, page, region, result_digest):
        connection.execute(
            "INSERT INTO ukb_recognition_checkpoints VALUES (?, ?, ?, ?) "
            "ON CONFLICT(request_id,page,region) DO NOTHING",
            (self.request_id, page, region, result_digest),
        )

    def failure(self, attempt, *, unknown=False):
        with (
            storage_stage(self.store.root, self.store.identity) as db,
            db.transaction() as connection,
        ):
            self.store.require_request(connection, self.request_id, self.owner)
            connection.execute(
                "UPDATE ukb_recognition_attempts SET state=? WHERE attempt_id=? "
                "AND state='dispatch_started'",
                ("unknown" if unknown else "failed", attempt.attempt_id),
            )
