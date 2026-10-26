"""Recognition lifecycle facts in the native database, sharing CAS and execution."""

RECOGNITION_SCHEMA = (
    """CREATE TABLE ukb_recognition_action_executions (
        operation_id TEXT NOT NULL,
        execution_id TEXT NOT NULL REFERENCES ukb_executions(execution_id),
        scope_id TEXT NOT NULL REFERENCES ukb_recognition_scopes(scope_id),
        unit_revision_id TEXT NOT NULL REFERENCES ukb_unit_revisions(unit_revision_id),
        PRIMARY KEY(operation_id,execution_id,unit_revision_id)
    )""",
    """CREATE TRIGGER ukb_recognition_action_execution_fixed BEFORE UPDATE
        ON ukb_recognition_action_executions
        BEGIN SELECT RAISE(ABORT, 'Recognition action execution is immutable'); END""",
    """CREATE TABLE ukb_recognition_request_claims (
        request_id TEXT NOT NULL REFERENCES ukb_recognition_requests(request_id),
        scope_id TEXT NOT NULL REFERENCES ukb_recognition_scopes(scope_id),
        baseline_manifest_digest TEXT REFERENCES ukb_blobs(digest),
        baseline_unit_revision_id TEXT REFERENCES ukb_unit_revisions(unit_revision_id),
        PRIMARY KEY(request_id,scope_id)
    )""",
    """CREATE TRIGGER ukb_recognition_claim_fixed BEFORE UPDATE ON ukb_recognition_request_claims
        BEGIN SELECT RAISE(ABORT, 'Recognition recovery claim is immutable'); END""",
    """CREATE TABLE ukb_recognition_reuses (
        request_id TEXT NOT NULL REFERENCES ukb_recognition_requests(request_id),
        page INTEGER NOT NULL, region TEXT NOT NULL,
        result_digest TEXT NOT NULL REFERENCES ukb_recognition_results(result_digest),
        PRIMARY KEY(request_id,page,region)
    )""",
    """CREATE TABLE ukb_recognition_scope_inputs (
        scope_id TEXT NOT NULL REFERENCES ukb_recognition_scopes(scope_id),
        unit_revision_id TEXT NOT NULL REFERENCES ukb_unit_revisions(unit_revision_id),
        baseline_revision_row INTEGER NOT NULL,
        execution_id TEXT NOT NULL REFERENCES ukb_executions(execution_id),
        PRIMARY KEY(scope_id,unit_revision_id)
    )""",
    """CREATE TABLE ukb_recognition_action_outcomes (
        operation_id TEXT PRIMARY KEY,
        scope_id TEXT NOT NULL REFERENCES ukb_recognition_scopes(scope_id),
        intent_digest TEXT NOT NULL,
        payload_digest TEXT NOT NULL REFERENCES ukb_blobs(digest)
    )""",
    """CREATE TABLE ukb_recognition_cloud_continuations (
        attempt_id TEXT PRIMARY KEY REFERENCES ukb_recognition_attempts(attempt_id),
        submission_id TEXT NOT NULL REFERENCES ukb_recognition_cloud_submissions(submission_id)
    )""",
    """CREATE TABLE ukb_recognition_inherited_steps (
        work_id TEXT NOT NULL REFERENCES ukb_compile_work(work_id), step_key TEXT NOT NULL,
        original_work_id TEXT NOT NULL REFERENCES ukb_compile_work(work_id),
        request_digest TEXT NOT NULL, result_digest TEXT NOT NULL REFERENCES ukb_blobs(digest),
        PRIMARY KEY(work_id,step_key)
    )""",
    """CREATE TRIGGER ukb_recognition_inheritance_fixed BEFORE UPDATE
        ON ukb_recognition_inherited_steps
        BEGIN SELECT RAISE(ABORT, 'Accepted work inheritance is immutable'); END""",
    """CREATE TABLE ukb_user_rounds (
        operation_id TEXT PRIMARY KEY, action TEXT NOT NULL, policy_digest TEXT NOT NULL,
        application_task_id TEXT NOT NULL, parent_application_task_id TEXT
    )""",
    """CREATE TABLE ukb_recognition_round_executions (
        operation_id TEXT NOT NULL REFERENCES ukb_user_rounds(operation_id),
        execution_id TEXT PRIMARY KEY REFERENCES ukb_executions(execution_id)
    )""",
    """CREATE TRIGGER ukb_recognition_round_execution_fixed BEFORE UPDATE
        ON ukb_recognition_round_executions
        BEGIN SELECT RAISE(ABORT, 'User round execution is immutable'); END""",
    """CREATE TABLE ukb_recognition_scopes (
        scope_id TEXT PRIMARY KEY, operation_id TEXT NOT NULL UNIQUE,
        generation TEXT NOT NULL, owner_hash TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('active', 'closed', 'interrupted'))
    )""",
    """CREATE TABLE ukb_recognition_requests (
        request_id TEXT PRIMARY KEY, operation_id TEXT NOT NULL UNIQUE,
        source_revision_id TEXT NOT NULL REFERENCES ukb_source_revisions(revision_id),
        scope_id TEXT NOT NULL REFERENCES ukb_recognition_scopes(scope_id),
        payload_digest TEXT NOT NULL REFERENCES ukb_blobs(digest),
        source_generation INTEGER NOT NULL CHECK (source_generation >= 0),
        unit_generation INTEGER NOT NULL CHECK (unit_generation >= 0),
        baseline_unit_revision_id TEXT REFERENCES ukb_unit_revisions(unit_revision_id),
        manifest_digest TEXT REFERENCES ukb_blobs(digest),
        unit_revision_id TEXT REFERENCES ukb_unit_revisions(unit_revision_id)
    )""",
    """CREATE TRIGGER ukb_recognition_target_fixed BEFORE UPDATE OF unit_revision_id
        ON ukb_recognition_requests WHEN OLD.unit_revision_id IS NOT NULL
        AND NEW.unit_revision_id IS NOT OLD.unit_revision_id
        BEGIN SELECT RAISE(ABORT, 'Recognition target is immutable'); END""",
    """CREATE TABLE ukb_recognition_assets (
        request_id TEXT NOT NULL REFERENCES ukb_recognition_requests(request_id),
        digest TEXT NOT NULL REFERENCES ukb_blobs(digest), media_type TEXT NOT NULL,
        byte_count INTEGER NOT NULL CHECK (byte_count>=0), PRIMARY KEY(request_id,digest)
    )""",
    """CREATE TABLE ukb_recognition_outcomes (
        request_id TEXT PRIMARY KEY REFERENCES ukb_recognition_requests(request_id),
        payload_digest TEXT NOT NULL REFERENCES ukb_blobs(digest)
    )""",
    """CREATE TRIGGER ukb_recognition_outcome_fixed BEFORE UPDATE ON ukb_recognition_outcomes
        BEGIN SELECT RAISE(ABORT, 'Recognition outcome is immutable'); END""",
    """CREATE TRIGGER ukb_recognition_request_fixed BEFORE UPDATE OF operation_id,
        source_revision_id, payload_digest, source_generation, unit_generation,
        baseline_unit_revision_id ON ukb_recognition_requests
        BEGIN SELECT RAISE(ABORT, 'Recognition request is immutable'); END""",
    """CREATE TRIGGER ukb_recognition_frozen_fixed BEFORE UPDATE OF manifest_digest
        ON ukb_recognition_requests WHEN OLD.manifest_digest IS NOT NULL
        AND NEW.manifest_digest IS NOT OLD.manifest_digest
        BEGIN SELECT RAISE(ABORT, 'Frozen recognition is immutable'); END""",
    """CREATE TABLE ukb_processing_recognition (
        processing_id TEXT PRIMARY KEY REFERENCES ukb_processing_versions(processing_id),
        request_id TEXT NOT NULL UNIQUE REFERENCES ukb_recognition_requests(request_id),
        manifest_digest TEXT NOT NULL REFERENCES ukb_blobs(digest),
        gate TEXT NOT NULL CHECK (gate IN
          ('ready', 'ready_with_gaps', 'paused_required_body_gap', 'no_usable_content'))
    )""",
    """CREATE TRIGGER ukb_processing_recognition_fixed BEFORE UPDATE ON ukb_processing_recognition
        BEGIN SELECT RAISE(ABORT, 'Processing recognition binding is immutable'); END""",
    """CREATE TABLE ukb_recognition_quotas (
        model_budget_id TEXT PRIMARY KEY REFERENCES ukb_model_budgets(model_budget_id),
        policy_digest TEXT NOT NULL, deadline_at REAL NOT NULL,
        max_calls INTEGER NOT NULL CHECK (max_calls>=0), used INTEGER NOT NULL CHECK (used>=0)
    )""",
    """CREATE TABLE ukb_recognition_vision_quotas (
        model_budget_id TEXT PRIMARY KEY REFERENCES ukb_model_budgets(model_budget_id),
        policy_digest TEXT NOT NULL, max_calls INTEGER NOT NULL CHECK (max_calls>=0),
        used INTEGER NOT NULL CHECK (used>=0)
    )""",
    """CREATE TABLE ukb_recognition_runs (
        run_id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES ukb_recognition_requests,
        execution_id TEXT NOT NULL REFERENCES ukb_executions(execution_id),
        model_budget_id TEXT NOT NULL REFERENCES ukb_model_budgets(model_budget_id),
        scope_id TEXT NOT NULL REFERENCES ukb_recognition_scopes(scope_id),
        generation TEXT NOT NULL,
        owns_execution INTEGER NOT NULL CHECK (owns_execution IN (0,1))
    )""",
    """CREATE TABLE ukb_recognition_attempts (
        attempt_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES ukb_recognition_runs(run_id),
        request_id TEXT NOT NULL REFERENCES ukb_recognition_requests(request_id),
        page INTEGER NOT NULL CHECK (page>=1),
        input_digest TEXT NOT NULL REFERENCES ukb_blobs(digest),
        backend TEXT NOT NULL CHECK (backend IN ('local_light','cloud_full')),
        state TEXT NOT NULL CHECK (state IN
          ('dispatch_started','unknown','job_known','candidate','verified','failed','interrupted')),
        result_digest TEXT REFERENCES ukb_blobs(digest)
    )""",
    """CREATE TABLE ukb_recognition_results (
        result_digest TEXT PRIMARY KEY REFERENCES ukb_blobs(digest),
        cache_key TEXT NOT NULL, input_scope TEXT NOT NULL CHECK (input_scope IN ('page','image')),
        profile_digest TEXT NOT NULL
    )""",
    "CREATE INDEX ukb_recognition_content_cache ON ukb_recognition_results(cache_key)",
    """CREATE TABLE ukb_recognition_checkpoints (
        request_id TEXT NOT NULL REFERENCES ukb_recognition_requests(request_id),
        page INTEGER NOT NULL CHECK (page>=1), region TEXT NOT NULL,
        result_digest TEXT NOT NULL REFERENCES ukb_recognition_results(result_digest),
        PRIMARY KEY (request_id,page,region)
    )""",
    """CREATE TRIGGER ukb_recognition_result_fixed BEFORE UPDATE ON ukb_recognition_results
        BEGIN SELECT RAISE(ABORT, 'Recognition content results are immutable'); END""",
    """CREATE TRIGGER ukb_recognition_checkpoint_fixed BEFORE UPDATE ON ukb_recognition_checkpoints
        BEGIN SELECT RAISE(ABORT, 'Recognition checkpoints are immutable'); END""",
    """CREATE TABLE ukb_recognition_cloud_submissions (
        submission_id TEXT PRIMARY KEY REFERENCES ukb_recognition_attempts(attempt_id),
        endpoint TEXT NOT NULL, model TEXT NOT NULL,
        input_digest TEXT NOT NULL REFERENCES ukb_blobs(digest),
        state TEXT NOT NULL CHECK (state IN
          ('dispatch_started','unknown','job_known','done','failed')),
        job_id TEXT, last_capture TEXT REFERENCES ukb_blobs(digest)
    )""",
    """CREATE TRIGGER ukb_recognition_cloud_identity BEFORE UPDATE OF endpoint,model,input_digest
        ON ukb_recognition_cloud_submissions
        BEGIN SELECT RAISE(ABORT, 'Cloud submission identity is immutable'); END""",
    """CREATE TABLE ukb_recognition_cloud_events (
        event_id TEXT PRIMARY KEY,
        model_budget_id TEXT NOT NULL REFERENCES ukb_model_budgets(model_budget_id),
        execution_id TEXT NOT NULL REFERENCES ukb_executions(execution_id),
        kind TEXT NOT NULL CHECK (kind IN ('poll','download')),
        reserved_bytes INTEGER NOT NULL CHECK (reserved_bytes>=0),
        actual_bytes INTEGER CHECK (actual_bytes>=0 AND actual_bytes<=reserved_bytes)
    )""",
)
