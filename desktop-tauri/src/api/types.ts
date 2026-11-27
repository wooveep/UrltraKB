/**
 * Stage 0 frozen TypeScript contracts aligned 100% with:
 * - ultrakb/validation_policy.py
 * - ultrakb/runtime/events.py (ultrakb.runtime.event.v1)
 * - ultrakb/parsing/contracts.py
 * - ultrakb/api_models.py & Sidecar routers
 */

export const RUNTIME_EVENT_SCHEMA = "ultrakb.runtime.event.v1" as const;

export type ValidationMode = "lenient" | "strict";

export type ValidationSeverity = "hard_error" | "auto_repaired" | "soft_warning";

export type PipelineStage =
  | "acquiring"
  | "parsing"
  | "indexing"
  | "compiling_summary"
  | "compiling_pages"
  | "publishing";

export type SuggestedAction =
  | "none"
  | "retry_page"
  | "retry_item"
  | "configure_parser"
  | "configure_capacity";

export interface DiagnosticItem {
  code: string;
  severity: ValidationSeverity;
  stage: PipelineStage;
  message: string;
  target_path: string | null;
  repair_action: string | null;
  recoverable: boolean;
  suggested_action: SuggestedAction;
}

export interface ValidationPolicy {
  mode: ValidationMode;
  allow_partial_publish: boolean;
  enable_llm_link_disambiguation: boolean;
  conservative_context_window: number;
  input_changed_retries: number;
}

export type RuntimeEventType =
  | "task.updated"
  | "unit.stage"
  | "unit.page_completed"
  | "unit.diagnostic"
  | "unit.heartbeat"
  | "unit.finished"
  | "chat.delta"
  | "chat.tool_call"
  | "chat.tool_done"
  | "chat.final"
  | "watch.updated"
  | "log.entry";

export type LogLevel = "debug" | "info" | "warning" | "error";

export interface EventProgress {
  current: number;
  total?: number | null;
  unit: string;
  percent?: number | null;
}

export interface EventUsage {
  prompt_tokens: number;
  completion_tokens: number;
  calls: number;
}

export interface EventDiagnostic {
  code: string;
  severity: ValidationSeverity;
  message: string;
  stage?: PipelineStage | null;
  target_path?: string | null;
  repair_action?: string | null;
  recoverable: boolean;
  suggested_action: SuggestedAction;
}

export interface RuntimeEvent {
  schema: typeof RUNTIME_EVENT_SCHEMA;
  seq: number;
  ts: string;
  type: RuntimeEventType;
  kb_id?: string | null;
  task_id?: string | null;
  source_id?: string | null;
  session_id?: string | null;
  stage?: PipelineStage | null;
  status?: string | null;
  message?: string | null;
  level?: LogLevel | null;
  progress?: EventProgress | null;
  diagnostic?: EventDiagnostic | null;
  usage?: EventUsage | null;
  payload?: Record<string, unknown> | null;
}

export type LayoutMode =
  | "fixed_layout"
  | "structured_markdown"
  | "fallback_text"
  | "retained_only";

export type ProviderHealth = "available" | "unavailable" | "degraded" | "disabled";

export interface ParserCapabilities {
  provider_id: string;
  extensions: string[];
  supports_layout_pdf: boolean;
  supports_ocr: boolean;
  requires_network: boolean;
  display_name: string;
  priority: number;
}

export interface ParserConfig {
  provider_id: string;
  enabled: boolean;
  endpoint?: string | null;
  api_key?: string | null;
  model?: string | null;
  executable_path?: string | null;
  timeout_seconds: number;
  options?: Record<string, unknown>;
}

export interface RedactedParserConfig {
  provider_id: string;
  enabled: boolean;
  endpoint?: string | null;
  has_api_key: boolean;
  model?: string | null;
  executable_path?: string | null;
  timeout_seconds: number;
}

export interface ParserProviderStatus {
  provider_id: string;
  capabilities: ParserCapabilities;
  available: boolean;
  health: ProviderHealth;
  reason?: string | null;
  version?: string | null;
  latency_ms?: number | null;
  config?: RedactedParserConfig;
}

export interface ParserProvidersResponse {
  kb?: string | null;
  active_provider: string;
  providers: ParserProviderStatus[];
}

export interface ValidationSettingsResponse {
  kb?: string | null;
  mode: ValidationMode;
  source: "default" | "global" | "kb" | string;
  policy: ValidationPolicy;
}

/* ==================== Sidecar & Host ==================== */

export interface SidecarConnection {
  baseUrl: string;
  token: string;
  port: number;
  pid: number;
  version: string;
  devMode: boolean;
  online: boolean;
  statusMessage?: string | null;
}

export interface RuntimeEnvironmentInfo {
  os: string;
  arch: string;
  webkitDmabufDisabled: boolean;
  webkitDmabufHint?: string | null;
  webview2Installed?: boolean | null;
  webview2Version?: string | null;
  webview2DownloadUrl?: string | null;
  webview2Hint?: string | null;
}

export interface HealthResponse {
  status: string;
  version?: string;
  pid?: number;
  latest_event_seq?: number;
}

/* ==================== Knowledge Bases ==================== */

export interface KbStorageIdentity {
  kb_id: string;
  generation: string;
}

export interface KbSummaryItem {
  name: string;
  path: string;
  storage_identity?: KbStorageIdentity | null;
  document_count: number;
  last_compile?: string | null;
  has_raw: boolean;
}

export interface KbListResponse {
  root: string;
  knowledge_bases: KbSummaryItem[];
}

export interface InitResponse {
  kb: string;
  created: boolean;
  message: string;
  upgraded_from?: number;
}

export interface KbOpenResponse {
  kb: string;
  schema_version: number;
  upgraded_from: number | null;
}

export interface StatusResponse {
  publication_id?: string | null;
  needs_refresh: Record<string, unknown>;
  directories: Record<string, number>;
  raw_count: number;
  total_indexed: number;
  last_compile?: string | null;
  last_lint?: string | null;
}

export interface DocumentItem {
  hash: string;
  name: string;
  type: string;
  display_type: string;
  pages?: number | null;
  source_id?: string | null;
  source_revision_id?: string | null;
  status?: string | null;
  message?: string | null;
  original_path?: string | null;
  validity?: string;
}

export interface ListResponse {
  publication_id?: string | null;
  documents: DocumentItem[];
  document_count: number;
  summaries: string[];
  concepts: string[];
  entities: string[];
  reports: string[];
}

export interface KbIntegrityReport {
  kb_dir: string;
  healthy: boolean;
  needs_repair: boolean;
  db_exists: boolean;
  wal_exists: boolean;
  shm_exists: boolean;
  missing_wal_shm: boolean;
  recoverable_wal_shm: boolean;
  symlink_violation: boolean;
  repair_marker_present: boolean;
  integrity_ok?: boolean | null;
  integrity_detail?: string | null;
  journals: string[];
  pages_count: number;
  structural_report?: string | null;
  issues: string[];
  guidance: string[];
}

export interface KbRecoverResponse {
  kb_dir: string;
  recovered: boolean;
  wal_shm_rebuilt: boolean;
  integrity_ok?: boolean | null;
  messages: string[];
  issues: string[];
  projection_status?: string | null;
}

export interface BatchRemovalPreviewRequest {
  kb: string;
  source_ids: string[];
  view_id?: string | null;
  keep_raw?: boolean;
  keep_empty?: boolean;
}

export interface BatchRemovalPreviewResponse {
  kb_dir: string;
  view_id: string;
  identities: Array<{ kind: string; value: string }>;
  names: string[];
  version: string;
  affected_pages: string[];
  lose_all_sources: string[];
  originals: string[];
  retained: string[];
  references_complete: boolean;
  keep_raw: boolean;
  keep_empty: boolean;
  legacy_deleted?: string[];
  legacy_modified?: string[];
  legacy_retained?: string[];
  legacy_empty?: string[];
  encoded_preview: string;
}

export interface CitationExtractTarget {
  target: string;
  path: string;
}

export interface CitationExtractResponse {
  targets: CitationExtractTarget[];
}

export interface CitationStorageIdentity {
  kb_id: string;
  generation: string | number;
}

export interface CitationReference {
  target: string;
  path: string;
  kind: "source" | "legacy" | "reference" | string;
  identity: string;
  name: string;
  returned: boolean;
  source_revision_id?: string | null;
  unit_id?: string | null;
  unit_revision_id?: string | null;
  view_id?: string | null;
  knowledge_revision_id?: string | null;
  stored_path?: string | null;
  stored_root?: string | null;
  digest?: string | null;
  locations?: Array<Record<string, unknown>>;
  publication_id?: string | null;
  storage_identity?: CitationStorageIdentity | null;
  provenance_storage_identity?: CitationStorageIdentity | null;
  historical_unknown?: boolean;
}

export interface CitationSnapshotPayload {
  version?: number;
  references: CitationReference[];
}

export type ChatCitationsField = CitationReference[] | CitationSnapshotPayload | null;

export interface ChatFocusPayload {
  kind: "document" | "wiki";
  id: string;
  label: string;
  source_id?: string | null;
  hash?: string | null;
  path?: string | null;
}

export interface CitationVerifyRequest {
  kb: string;
  reference: Record<string, unknown>;
  historical_unknown?: boolean;
}

export interface CitationVerifyResponse {
  kb: string;
  content: string;
  note: string;
  assets: unknown;
}

/* ==================== Runtime Tasks & Diagnostics ==================== */

export type DocumentFinalStatus =
  | "PENDING"
  | "RUNNING"
  | "SUCCEEDED"
  | "SUCCEEDED_WITH_WARNINGS"
  | "PARTIAL_PUBLISHED"
  | "RETAINED_ONLY"
  | "FAILED"
  | "SKIPPED";

export interface DeferredPageItem {
  source_id?: string;
  page_path: string;
  unit_id?: string | null;
  unit_revision_id?: string | null;
  unit_label?: string | null;
  reason_code?: string;
  reason_message?: string;
  reason?: string;
  status?: "pending" | "resolved" | "dismissed" | string;
  attempts?: number;
  created_at?: string;
  updated_at?: string;
  title?: string | null;
  stage?: PipelineStage;
  recoverable?: boolean;
}

export interface SourceDiagnosticsResponse {
  kb: string;
  source_id: string;
  source_name?: string;
  final_status?: DocumentFinalStatus;
  diagnostics: DiagnosticItem[];
  deferred_pages: DeferredPageItem[];
  counts?: {
    hard_error: number;
    auto_repaired: number;
    soft_warning: number;
    deferred_pending: number;
  };
  storage_available?: boolean;
  updated_at?: string | null;
  vlm_unknown_pages?: number[];
  vlm_revalidation_pages?: number[];
}

export interface VlmResubmissionPreview extends Record<string, unknown> {
  vlm_resubmission: {
    pages: number[];
    max_model_calls: number | null;
    max_ocr_calls: number;
  };
}

export interface RuntimeTaskUnit {
  source_id: string;
  name: string;
  input_path?: string | null;
  stage?: PipelineStage | null;
  status: DocumentFinalStatus | string;
  progress?: EventProgress | null;
  usage?: EventUsage | null;
  diagnostics: DiagnosticItem[];
  deferred_pages?: DeferredPageItem[];
  message?: string | null;
  last_heartbeat_at?: string | null;
}

export interface RuntimeTaskDetail {
  task_id: string;
  kb: string;
  kind: string;
  status: "queued" | "running" | "paused" | "completed" | "partial" | "failed" | "stopped" | string;
  created_at?: string;
  updated_at?: string;
  progress?: EventProgress | null;
  usage?: EventUsage | null;
  units: RuntimeTaskUnit[];
  source_ids?: string[];
  queued_retry_recoverable?: boolean;
  retry_of?: string | null;
  summary?: {
    total: number;
    succeeded: number;
    auto_repaired: number;
    soft_warnings: number;
    deferred_pages: number;
    failed: number;
  };
}

export interface ImportLocalRequest {
  kb: string;
  paths?: string[];
  urls?: string[];
  recursive?: boolean;
  validation_mode?: ValidationMode;
}

export interface ImportLocalResponse {
  task_id: string;
  kb: string;
  kb_dir: string;
  submitted_count: number;
  skipped_paths: Array<{ path: string; reason: string }>;
  task: RuntimeTaskDetail;
}

export interface RetryTaskResponse {
  task_id: string;
  retry_of: string;
  task: RuntimeTaskDetail;
}

export interface RetrySourcePagesResponse {
  task_id: string;
  source_id: string;
  kb: string;
  mode: "refresh_pages" | "retry_source" | "retry_deferred_pages";
  page_paths: string[];
  deferred_matched?: number;
  task: RuntimeTaskDetail;
}

export interface WatchEventItem {
  ts: number;
  event: string;
  data: Record<string, unknown>;
}

export interface WatchStatusResponse {
  kb: string;
  active: boolean;
  started_at?: number | null;
  raw_dir?: string | null;
  debounce?: number | null;
  counters: Record<string, number>;
  recent_events: WatchEventItem[];
}

/* ==================== Wiki Pages & Sources ==================== */

export interface PageResponse {
  publication_id?: string | null;
  version?: string | null;
  path: string;
  content: string;
  validity: string;
  knowledge_revision_id?: string | null;
  source_revision_ids?: string[];
}

export interface PageLinksResponse {
  publication_id?: string | null;
  status: string;
  target: string;
  outlinks: string[];
  backlinks: string[];
}

export interface PageEditResponse {
  publication_id?: string | null;
  version?: string | null;
  status: string;
  target: string;
  ghosts_stripped: string[];
  content?: string | null;
}

export interface DocumentSourceResponse {
  hash: string;
  name: string;
  doc_name: string;
  type: string;
  format: string;
  content: string;
  pages?: number | null;
  page_range?: number[];
  source_id?: string | null;
  unit_revision_id?: string | null;
  images?: Array<{ path?: string; page?: number; caption?: string }>;
  content_state?: string;
  message?: string | null;
}

/* ==================== Chat ==================== */

export interface ChatSessionItem {
  view_id?: string;
  id: string;
  title: string;
  turn_count: number;
  updated_at: string;
  model: string;
  version?: string;
}

export interface ChatSessionListResponse {
  kb: string;
  sessions: ChatSessionItem[];
  next_after?: string | null;
}

export interface ChatTraceStep {
  kind: "text" | "tool" | string;
  text?: string | null;
  name?: string | null;
  arguments?: string | null;
  tool_call_id?: string | null;
  status?: "running" | "done" | "error";
}

export interface ChatSessionLoadResponse {
  session_id: string;
  title: string;
  turn_count: number;
  user_turns: string[];
  assistant_texts: string[];
  submission_ids?: string[];
  answer_outcomes?: Array<string | null>;
  assistant_traces?: ChatTraceStep[][];
  assistant_citations?: ChatCitationsField[];
  citations?: ChatCitationsField[];
  version: string;
}

export interface ChatResponse {
  session_id: string;
  answer: string;
  turn_count: number;
  usage?: Record<string, number | null> | null;
  answer_outcome?: "answered" | "partial" | "insufficient_evidence" | "evidence_rejected" | null;
  citations?: ChatCitationsField;
}

/* ==================== Graph ==================== */

export interface GraphNode {
  id: string;
  label: string;
  type: string;
  description: string;
  sources: string[];
  out: number;
  in: number;
}

export interface GraphEdge {
  source: string;
  target: string;
}

export interface GraphResponse {
  publication_id?: string | null;
  nodes: GraphNode[];
  edges: GraphEdge[];
  types: string[];
}

/* ==================== Lint & Studio ==================== */

export interface LintResponse {
  skipped: boolean;
  reason?: string | null;
  message: string;
  structural_report?: string | null;
  knowledge_report?: string | null;
  report_path?: string | null;
  lint_files_changed?: number | null;
  lint_ghosts_removed?: number | null;
  quality?: string[];
  unfinished?: string[];
}

export interface DeckListResponse {
  decks: Array<{ name: string }>;
}

export interface DeckResponse {
  name: string;
  status: string;
  path: string;
}

export interface SkillListResponse {
  skills: Array<{ name: string }>;
}

export interface SkillResponse {
  name: string;
  status: string;
  path: string;
}

export interface DocxTemplateItem {
  id: string;
  name: string;
  filename: string;
  builtin?: boolean;
  mode: "placeholder" | "style_outline" | string;
  placeholders: string[];
  headings: string[];
  table_count?: number;
  created_at?: string | null;
}

export interface DocxDocumentItem {
  name: string;
  title: string;
  template_id: string;
  template_name: string;
  intent: string;
  path: string;
  size_bytes: number;
  created_at: string;
}

export interface DocxDocumentPreview extends DocxDocumentItem {
  preview_html: string;
  content_version: string;
}

/* ==================== Settings & Connections ==================== */

export type CompileProfile = "standard" | "fast";
export type IndexReasoningEffort = "default" | "low" | "none";
export type AnswerStyle = "natural" | "concise" | "audit";
export type AnswerReasoningEffort = "default" | "none" | "low" | "medium" | "high";

export interface ModelPolicyConfig {
  concurrency?: number;
  retries?: number;
  backoff?: number;
  max_calls?: number | null;
  deadline_seconds?: number | null;
}

export interface OcrConfigValues {
  mode: "off" | "auto";
  backend: "local_light" | "cloud_full";
  profile?: string;
  endpoint: string;
  model: string;
  discovered_attachments?: "deferred" | "allowed";
}

export interface VisionConfigValues {
  enabled: boolean;
  source: "reuse_main" | "dedicated";
  model: string;
  endpoint?: string | null;
  verified_connection?: string | null;
  max_calls: number;
  max_output_tokens?: number;
}

export interface LocalOcrStatusResponse {
  available: boolean;
  active_source: "offline_package" | "python_env" | "none";
  locked_profile: {
    installed: boolean;
    profile_id: string;
    path: string;
    engine_version: string;
    runtime_version: string;
    reason?: string | null;
  };
  python_package: {
    installed: boolean;
    module?: string | null;
  };
  can_install_online: boolean;
  online_install_reason?: string | null;
  install_hint: string;
}

export interface LocalOcrExportResponse {
  path: string;
  profile_id: string;
  sha256: string;
}

export interface PaddleOcrTestResponse {
  ok: boolean;
  endpoint: string;
  model: string;
  status_code?: number | null;
  latency_ms: number;
  message: string;
}

export interface VisionTestResponse {
  verified: boolean;
  verified_connection?: string | null;
  source: "reuse_main" | "dedicated";
  model: string;
  message: string;
}

export interface GlobalConfigResponse {
  model: string;
  index_model?: string | null;
  index_reasoning_effort?: IndexReasoningEffort | null;
  compile_profile?: CompileProfile;
  compile_concurrency?: number;
  document_summary_concurrency?: number;
  model_policy?: ModelPolicyConfig | null;
  ocr?: OcrConfigValues;
  vision?: VisionConfigValues;
  language: string;
  answer_style?: AnswerStyle;
  answer_temperature?: number | null;
  answer_reasoning_effort?: AnswerReasoningEffort | null;
  pageindex_threshold: number;
  pdf_short_max_pages: number;
  office_runtime_path?: string | null;
  office_timeout_seconds: number;
  download_remote_assets: boolean;
  entity_types: string[];
  kb_root: string;
  kb_root_env_pinned: boolean;
  openai_api_base?: string | null;
  has_api_key: boolean;
  ocr_has_key?: boolean;
  vision_has_key?: boolean;
}

export interface KbConfigResponse {
  model: string;
  index_model?: string | null;
  index_reasoning_effort?: IndexReasoningEffort | null;
  compile_profile?: CompileProfile;
  compile_concurrency?: number;
  document_summary_concurrency?: number;
  model_policy?: ModelPolicyConfig | null;
  ocr?: OcrConfigValues;
  vision?: VisionConfigValues;
  language: string;
  answer_style?: AnswerStyle;
  answer_temperature?: number | null;
  answer_reasoning_effort?: AnswerReasoningEffort | null;
  pageindex_threshold: number;
  pdf_short_max_pages: number;
  office_runtime_path?: string | null;
  office_timeout_seconds: number;
  download_remote_assets: boolean;
  entity_types: string[];
  openai_api_base?: string | null;
  has_api_key: boolean;
  ocr_has_key?: boolean;
  vision_has_key?: boolean;
  sources: Record<string, "kb" | "global" | "default">;
  global_values: Record<string, unknown>;
}

export interface ConnectionTemplate {
  name: string;
  model?: string | null;
  base_url?: string | null;
  guide?: string | null;
  explanation: string;
}

export interface ConnectionStateResponse {
  kb?: string | null;
  state: "passed" | "failed" | "unverified" | "testing" | "missing" | string;
  model: string;
  message: string;
  sources: Record<string, string>;
  tested_at?: string | null;
  capabilities: string[];
  code?: string | null;
  capacity_ready?: boolean | null;
}

export type NavSection =
  | "overview"
  | "import"
  | "wiki"
  | "chat"
  | "graph"
  | "lint"
  | "studio"
  | "settings";

export interface DistributionFile {
  name: string;
  kind: "source" | "licenses" | "notice" | "components" | "build";
  size: number;
  sha256: string;
}

export interface DistributionSummary {
  status: "development" | "packaged";
  version: string;
  commit: string | null;
  source_license: string;
  distribution_terms: string;
  files: DistributionFile[];
  source_archive?: DistributionFile;
}
