import { formatFriendlyError, type FriendlyErrorInfo } from "../utils/friendlyErrors";
import {
  runChatSseStream,
  type StreamChatHandlers,
  type StreamChatPayload,
} from "./chatStream";
import { normalizeRuntimeTask } from "./taskNormalizer";
import { resolveSidecarConnection, restartSidecarHost } from "./tauriBridge";
import type { ApiProtocol } from "./providerTypes";
import type {
  BatchRemovalPreviewRequest,
  BatchRemovalPreviewResponse,
  ChatFocusPayload,
  ChatResponse,
  ChatSessionListResponse,
  ChatSessionLoadResponse,
  CitationExtractResponse,
  CitationReference,
  CitationVerifyRequest,
  CitationVerifyResponse,
  ConnectionStateResponse,
  ConnectionTemplate,
  DeckListResponse,
  DeckResponse,
  DistributionSummary,
  DocumentSourceResponse,
  DocxDocumentItem,
  DocxDocumentPreview,
  DocxTemplateItem,
  GlobalConfigResponse,
  GraphResponse,
  HealthResponse,
  ImportLocalRequest,
  ImportLocalResponse,
  InitResponse,
  KbConfigResponse,
  KbIntegrityReport,
  KbListResponse,
  KbOpenResponse,
  KbRecoverResponse,
  KbStorageIdentity,
  LintResponse,
  ListResponse,
  LocalOcrExportResponse,
  LocalOcrStatusResponse,
  PaddleOcrTestResponse,
  PageEditResponse,
  PageLinksResponse,
  PageResponse,
  ParserConfig,
  ParserProviderStatus,
  ParserProvidersResponse,
  RetrySourcePagesResponse,
  RetryTaskResponse,
  RuntimeTaskDetail,
  SidecarConnection,
  SkillListResponse,
  SkillResponse,
  SourceDiagnosticsResponse,
  StatusResponse,
  ValidationMode,
  ValidationSettingsResponse,
  VisionTestResponse,
  WatchStatusResponse,
} from "./types";

export { formatFriendlyError, normalizeRuntimeTask };
export type { FriendlyErrorInfo };

/**
 * Normalize backend citation snapshot payloads (flat list, `{ version, references }`,
 * or grouped `{ references }[]`) into a clean flat array of `CitationReference`.
 */
export function normalizeCitationReferences(raw: unknown): CitationReference[] {
  if (!raw) return [];
  const collect = (items: unknown[]): CitationReference[] => {
    const out: CitationReference[] = [];
    for (const item of items) {
      if (!item || typeof item !== "object") continue;
      const rec = item as Record<string, unknown>;
      if (Array.isArray(rec.references)) {
        const groupHistorical = Boolean(rec.historical_unknown);
        for (const sub of rec.references) {
          if (sub && typeof sub === "object" && typeof (sub as Record<string, unknown>).path === "string") {
            const ref = sub as CitationReference;
            out.push({
              ...ref,
              returned: Boolean(ref.returned),
              historical_unknown: ref.historical_unknown ?? groupHistorical,
            });
          }
        }
      } else if (typeof rec.path === "string" || typeof rec.target === "string") {
        const ref = rec as unknown as CitationReference;
        const path = typeof ref.path === "string" && ref.path ? ref.path : String(ref.target ?? "");
        out.push({
          ...ref,
          target: typeof ref.target === "string" && ref.target ? ref.target : path,
          path,
          kind: typeof ref.kind === "string" ? ref.kind : "reference",
          identity: typeof ref.identity === "string" ? ref.identity : path.replace(/\.md$/i, ""),
          name: typeof ref.name === "string" ? ref.name : path,
          returned: Boolean(ref.returned),
        });
      }
    }
    return out;
  };

  if (Array.isArray(raw)) {
    return collect(raw);
  }
  if (typeof raw === "object" && Array.isArray((raw as { references?: unknown }).references)) {
    return collect((raw as { references: unknown[] }).references);
  }
  return [];
}

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly code?: string;

  constructor(status: number, detail: string, code?: string) {
    super(status > 0 ? `HTTP ${status}: ${detail}` : detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

export interface ClientOptions {
  connectionProvider?: () => Promise<SidecarConnection>;
  fetchImpl?: typeof fetch;
}

export class UltraKbClient {
  private connection: SidecarConnection | null = null;
  private connectionRequest: Promise<SidecarConnection> | null = null;
  private connectionRevision = 0;
  private readyWaiters: Array<(conn: SidecarConnection) => void> = [];
  private readonly connectionProvider: () => Promise<SidecarConnection>;
  private readonly fetchImpl: typeof fetch;

  constructor(options: ClientOptions = {}) {
    this.connectionProvider = options.connectionProvider ?? resolveSidecarConnection;
    this.fetchImpl = options.fetchImpl ?? ((...args) => fetch(...args));
  }

  async ensureConnection(forceRefresh = false): Promise<SidecarConnection> {
    if (
      !this.connection ||
      forceRefresh ||
      !this.connection.online ||
      this.connection.port === 0 ||
      this.connection.version === "initializing"
    ) {
      if (this.connectionRequest) return this.connectionRequest;
      const revision = this.connectionRevision;
      const pending = this.connectionProvider().then((conn) => {
        if (revision === this.connectionRevision) this.setConnection(conn);
        return this.connection ?? conn;
      }).finally(() => {
        if (this.connectionRequest === pending) this.connectionRequest = null;
      });
      this.connectionRequest = pending;
      return pending;
    }
    return this.connection;
  }

  getCachedConnection(): SidecarConnection | null {
    return this.connection;
  }

  setConnection(conn: SidecarConnection): void {
    this.connection = conn;
    this.connectionRevision += 1;
    if (conn.online || conn.version !== "initializing") {
      const waiters = this.readyWaiters.splice(0, this.readyWaiters.length);
      for (const resolve of waiters) {
        resolve(conn);
      }
    }
  }

  /**
   * Wait briefly while deferred Rust Sidecar startup is still in `"initializing"` state
   * so user clicks right after launch never fire requests against `http://127.0.0.1:0`.
   */
  private async waitForReadyConnection(
    signal?: AbortSignal,
    timeoutMs = 15_000,
  ): Promise<SidecarConnection> {
    let conn = await this.ensureConnection();
    const deadline = Date.now() + timeoutMs;

    while (!conn.online && conn.version === "initializing" && Date.now() < deadline) {
      if (signal?.aborted) {
        throw new DOMException("Aborted", "AbortError");
      }
      const next = await new Promise<SidecarConnection | null>((resolve) => {
        const timer = setTimeout(() => {
          const idx = this.readyWaiters.indexOf(onReady);
          if (idx >= 0) this.readyWaiters.splice(idx, 1);
          resolve(null);
        }, 120);
        const onReady = (readyConn: SidecarConnection) => {
          clearTimeout(timer);
          resolve(readyConn);
        };
        this.readyWaiters.push(onReady);
      });
      conn = next ?? (await this.ensureConnection(true));
    }

    if (!conn.online || conn.port === 0) {
      throw new Error(
        conn.statusMessage || "本地引擎 (Sidecar) 尚未就绪或已离线，请点击左下角状态点重启引擎。",
      );
    }
    return conn;
  }

  async restartSidecar(): Promise<SidecarConnection> {
    const conn = await restartSidecarHost();
    this.setConnection(conn);
    return conn;
  }

  getDistribution(signal?: AbortSignal): Promise<DistributionSummary> {
    return this.request("GET", "/api/v1/distribution", { signal });
  }

  async getDistributionFile(name: string, signal?: AbortSignal): Promise<Response> {
    const { baseUrl } = await this.waitForReadyConnection(signal);
    const url = `${baseUrl.replace(/\/+$/, "")}/api/v1/distribution/files/${encodeURIComponent(name)}`;
    const response = await this.fetchImpl(url, { signal });
    if (!response.ok) {
      throw new ApiError(response.status, "发行文件无法读取或未通过校验。");
    }
    return response;
  }

  requestJson<T>(
    method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
    path: string,
    options: {
      query?: Record<string, string | number | boolean | undefined | null>;
      body?: unknown;
      signal?: AbortSignal;
    } = {},
  ): Promise<T> {
    return this.request<T>(method, path, options);
  }

  private async request<T>(
    method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
    path: string,
    options: {
      query?: Record<string, string | number | boolean | undefined | null>;
      body?: unknown;
      signal?: AbortSignal;
    } = {},
  ): Promise<T> {
    const conn = await this.waitForReadyConnection(options.signal);
    const base = conn.baseUrl.replace(/\/+$/, "");
    const search = new URLSearchParams();
    if (options.query) {
      for (const [key, value] of Object.entries(options.query)) {
        if (value !== undefined && value !== null && value !== "") {
          search.set(key, String(value));
        }
      }
    }
    const qs = search.toString();
    const url = `${base}${path}${qs ? `?${qs}` : ""}`;

    const headers: Record<string, string> = {
      Accept: "application/json",
    };
    if (conn.token) {
      headers.Authorization = `Bearer ${conn.token}`;
    }
    if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
    }

    const res = await this.fetchImpl(url, {
      method,
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: options.signal,
    });

    if (!res.ok) {
      let detail = res.statusText || "Request failed";
      try {
        const errJson = (await res.json()) as {
          detail?: unknown;
          message?: unknown;
          error?: { message?: unknown } | string;
        };
        if (typeof errJson.detail === "string") {
          detail = errJson.detail;
        } else if (typeof errJson.message === "string") {
          detail = errJson.message;
        } else if (
          errJson.error &&
          typeof errJson.error === "object" &&
          typeof errJson.error.message === "string"
        ) {
          detail = errJson.error.message;
        } else if (typeof errJson.error === "string") {
          detail = errJson.error;
        } else if (errJson.detail !== undefined) {
          detail = JSON.stringify(errJson.detail);
        }
      } catch {
        const text = await res.text().catch(() => "");
        if (text) detail = text;
      }
      throw new ApiError(res.status, detail);
    }

    if (res.status === 204) {
      return undefined as T;
    }
    return (await res.json()) as T;
  }

  /* ==================== Health & Meta ==================== */

  getHealth(): Promise<HealthResponse> {
    return this.request<HealthResponse>("GET", "/api/v1/health");
  }

  /* ==================== Knowledge Bases ==================== */

  listKbs(): Promise<KbListResponse> {
    return this.request<KbListResponse>("GET", "/api/v1/kbs");
  }

  openKb(
    kb: string, expectedPath?: string, identity?: KbStorageIdentity | null,
  ): Promise<KbOpenResponse> {
    return this.request<KbOpenResponse>("POST", "/api/v1/kb/open", {
      body: { kb, expected_path: expectedPath, expected_storage_identity: identity },
    });
  }

  initKb(payload: {
    kb: string;
    path?: string | null;
    model?: string | null;
    api_key?: string | null;
    openai_api_base?: string | null;
    open_existing?: boolean;
  }): Promise<InitResponse> {
    return this.request<InitResponse>("POST", "/api/v1/init", { body: payload });
  }

  deleteKb(kb: string, confirmName: string): Promise<{ deleted: boolean; kb: string }> {
    return this.request("POST", "/api/v1/kb/delete", {
      body: { kb, confirm_name: confirmName },
    });
  }

  getStatus(kb: string): Promise<StatusResponse> {
    return this.request<StatusResponse>("POST", "/api/v1/status", { body: { kb } });
  }

  listDocuments(kb: string): Promise<ListResponse> {
    return this.request<ListResponse>("POST", "/api/v1/list", { body: { kb } });
  }

  diagnoseKb(target: string | { path: string }): Promise<KbIntegrityReport> {
    return this.request<KbIntegrityReport>("POST", "/api/v1/admin/kb/diagnose", {
      body: typeof target === "string" ? { kb: target } : target,
    });
  }

  recoverKb(payload: {
    kb?: string;
    path?: string;
    rebuild_wal_shm?: boolean;
    run_repair?: boolean;
  }): Promise<KbRecoverResponse> {
    return this.request<KbRecoverResponse>("POST", "/api/v1/admin/kb/recover", {
      body: {
        rebuild_wal_shm: true,
        run_repair: true,
        ...payload,
      },
    });
  }

  previewBatchRemoval(payload: BatchRemovalPreviewRequest): Promise<BatchRemovalPreviewResponse> {
    return this.request<BatchRemovalPreviewResponse>("POST", "/api/v1/admin/batch-remove/preview", {
      body: payload,
    });
  }

  extractCitations(markdown: string): Promise<CitationExtractResponse> {
    return this.request<CitationExtractResponse>("POST", "/api/v1/admin/citations/extract", {
      body: { markdown },
    });
  }

  verifyCitation(payload: CitationVerifyRequest): Promise<CitationVerifyResponse> {
    return this.request<CitationVerifyResponse>("POST", "/api/v1/admin/citations/verify", {
      body: payload,
    });
  }

  readCitationPage(payload: { kb: string; reference: Record<string, unknown>; page: number })
    : Promise<DocumentSourceResponse> {
    return this.request<DocumentSourceResponse>("POST", "/api/v1/admin/citations/page", {
      body: payload,
    });
  }

  /* ==================== Runtime Tasks & Resilient Ingest ==================== */

  async importLocal(payload: ImportLocalRequest): Promise<ImportLocalResponse> {
    const raw = await this.request<Record<string, unknown>>(
      "POST",
      "/api/v1/runtime/tasks/import-local",
      { body: payload },
    );
    const taskRaw = (raw.task as Record<string, unknown> | undefined) ?? {};
    return {
      task_id: String(raw.task_id ?? taskRaw.id ?? ""),
      kb: String(raw.kb ?? payload.kb),
      kb_dir: String(raw.kb_dir ?? taskRaw.kb_dir ?? ""),
      submitted_count: Number(raw.submitted_count ?? 0),
      skipped_paths: Array.isArray(raw.skipped_paths)
        ? (raw.skipped_paths as Array<{ path: string; reason: string }>)
        : [],
      task: normalizeRuntimeTask(taskRaw),
    };
  }

  async listRuntimeTasks(kb?: string): Promise<{ tasks: RuntimeTaskDetail[]; total: number }> {
    const raw = await this.request<{ tasks: Array<Record<string, unknown>>; total?: number }>(
      "GET",
      "/api/v1/runtime/tasks",
      { query: { kb } },
    );
    const tasks = (raw.tasks ?? []).map(normalizeRuntimeTask);
    return { tasks, total: raw.total ?? tasks.length };
  }

  async getRuntimeTask(taskId: string): Promise<RuntimeTaskDetail> {
    const raw = await this.request<Record<string, unknown>>(
      "GET",
      `/api/v1/runtime/tasks/${encodeURIComponent(taskId)}`,
    );
    return normalizeRuntimeTask(raw);
  }

  async stopRuntimeTask(taskId: string): Promise<RuntimeTaskDetail> {
    const raw = await this.request<Record<string, unknown>>(
      "POST",
      `/api/v1/runtime/tasks/${encodeURIComponent(taskId)}/stop`,
    );
    return normalizeRuntimeTask(raw);
  }

  async retryRuntimeTask(
    taskId: string,
    payload?: { indices?: number[] },
  ): Promise<RetryTaskResponse> {
    const raw = await this.request<Record<string, unknown>>(
      "POST",
      `/api/v1/runtime/tasks/${encodeURIComponent(taskId)}/retry`,
      { body: payload ?? {} },
    );
    const taskRaw = (raw.task as Record<string, unknown> | undefined) ?? {};
    return {
      task_id: String(raw.task_id ?? taskRaw.id ?? ""),
      retry_of: String(raw.retry_of ?? taskId),
      task: normalizeRuntimeTask(taskRaw),
    };
  }

  async retrySourcePages(
    sourceId: string,
    payload: {
      kb: string;
      page_paths?: string[];
      unit_revision_id?: string;
      view_id?: string | null;
      retry_failed_response?: boolean;
      full_source?: boolean;
      deferred_only?: boolean;
    },
  ): Promise<RetrySourcePagesResponse> {
    const raw = await this.request<Record<string, unknown>>(
      "POST",
      `/api/v1/runtime/sources/${encodeURIComponent(sourceId)}/retry-pages`,
      { body: payload },
    );
    const taskRaw = (raw.task as Record<string, unknown> | undefined) ?? {};
    return {
      task_id: String(raw.task_id ?? taskRaw.id ?? ""),
      source_id: String(raw.source_id ?? sourceId),
      kb: String(raw.kb ?? payload.kb),
      mode:
        raw.mode === "refresh_pages" || raw.mode === "retry_deferred_pages"
          ? raw.mode
          : "retry_source",
      page_paths: Array.isArray(raw.page_paths) ? (raw.page_paths as string[]) : [],
      deferred_matched:
        typeof raw.deferred_matched === "number" ? raw.deferred_matched : undefined,
      task: normalizeRuntimeTask(taskRaw),
    };
  }

  getSourceDiagnostics(sourceId: string, kb: string): Promise<SourceDiagnosticsResponse> {
    return this.request<SourceDiagnosticsResponse>(
      "GET",
      `/api/v1/runtime/sources/${encodeURIComponent(sourceId)}/diagnostics`,
      { query: { kb } },
    );
  }

  previewVlmResubmission(
    kb: string, sourceId: string,
  ): Promise<import("./types").VlmResubmissionPreview> {
    return this.request("POST", "/api/v1/recognition/preview", {
      body: { kb, source_id: sourceId, action: "resubmit_unknown" },
    });
  }

  async confirmVlmResubmission(
    kb: string, preview: import("./types").VlmResubmissionPreview,
  ): Promise<void> {
    await this.request("POST", "/api/v1/recognition/continue", { body: { kb, preview } });
  }

  /* ==================== Watch ==================== */

  getWatchStatus(kb: string): Promise<WatchStatusResponse> {
    return this.request<WatchStatusResponse>("POST", "/api/v1/watch/status", { body: { kb } });
  }

  startWatch(kb: string, debounce = 2.0): Promise<WatchStatusResponse> {
    return this.request<WatchStatusResponse>("POST", "/api/v1/watch/start", {
      body: { kb, debounce },
    });
  }

  stopWatch(kb: string): Promise<WatchStatusResponse> {
    return this.request<WatchStatusResponse>("POST", "/api/v1/watch/stop", { body: { kb } });
  }

  /* ==================== Wiki Pages ==================== */

  readPage(kb: string, path: string): Promise<PageResponse> {
    return this.request<PageResponse>("POST", "/api/v1/page", { body: { kb, path } });
  }

  savePage(payload: {
    kb: string;
    path: string;
    content: string;
    publication_id: string;
    version: string;
  }): Promise<PageEditResponse> {
    return this.request<PageEditResponse>("PUT", "/api/v1/page", { body: payload });
  }

  getPageLinks(kb: string, path: string): Promise<PageLinksResponse> {
    return this.request<PageLinksResponse>("POST", "/api/v1/page/links", {
      body: { kb, path },
    });
  }

  /* ==================== Document Sources ==================== */

  readDocumentSource(payload: {
    kb: string;
    hash: string;
    pages?: string;
    source_revision_id?: string | null;
  }): Promise<DocumentSourceResponse> {
    return this.request<DocumentSourceResponse>("POST", "/api/v1/document/source", {
      body: payload,
    });
  }

  /* ==================== Chat ==================== */

  listChatSessions(kb: string): Promise<ChatSessionListResponse> {
    return this.request<ChatSessionListResponse>("POST", "/api/v1/chat/sessions", {
      body: { kb, limit: 63 },
    });
  }

  loadChatSession(kb: string, sessionId: string): Promise<ChatSessionLoadResponse> {
    return this.request<ChatSessionLoadResponse>("POST", "/api/v1/chat/sessions/load", {
      body: { kb, session_id: sessionId, limit: 63 },
    });
  }

  deleteChatSession(kb: string, sessionId: string, version?: string): Promise<{ deleted: boolean }> {
    return this.request("POST", "/api/v1/chat/sessions/delete", {
      body: { kb, session_id: sessionId, version: version || undefined },
    });
  }

  sendChat(payload: {
    kb: string;
    message: string;
    session_id?: string | null;
    focus?: ChatFocusPayload | Record<string, unknown> | string | null;
  }): Promise<ChatResponse> {
    return this.request<ChatResponse>("POST", "/api/v1/chat", {
      body: { ...payload, stream: false },
    });
  }

  /**
   * Stream chat over SSE via POST /api/v1/chat with stream: true.
   * Reuses the shared `parseSseFrames` parser (including `\r\n` normalization).
   */
  async streamChat(payload: StreamChatPayload, handlers: StreamChatHandlers): Promise<void> {
    const conn = await this.waitForReadyConnection(handlers.signal);
    await runChatSseStream(
      conn,
      this.fetchImpl,
      (status, detail, code) => new ApiError(status, detail, code),
      payload,
      handlers,
    );
  }

  /* ==================== Graph ==================== */

  getGraph(kb: string): Promise<GraphResponse> {
    return this.request<GraphResponse>("POST", "/api/v1/graph", { body: { kb } });
  }

  /* ==================== Lint & Studio ==================== */

  runLint(kb: string, fix = false): Promise<LintResponse> {
    return this.request<LintResponse>("POST", "/api/v1/lint", { body: { kb, fix } });
  }

  listDecks(kb: string): Promise<DeckListResponse> {
    return this.request<DeckListResponse>("GET", "/api/v1/deck", { query: { kb } });
  }

  createDeck(payload: {
    kb: string;
    name: string;
    intent: string;
    skill_name?: string | null;
    replace?: boolean;
  }): Promise<DeckResponse> {
    return this.request<DeckResponse>("POST", "/api/v1/deck", {
      body: { ...payload, stream: false },
    });
  }

  async getDeckHtml(kb: string, name: string, signal?: AbortSignal): Promise<string> {
    const conn = await this.waitForReadyConnection(signal);
    const base = conn.baseUrl.replace(/\/+$/, "");
    const search = new URLSearchParams({ kb });
    const url = `${base}/api/v1/deck/${encodeURIComponent(name)}?${search.toString()}`;
    const headers: Record<string, string> = { Accept: "text/html" };
    if (conn.token) {
      headers.Authorization = `Bearer ${conn.token}`;
    }
    const res = await this.fetchImpl(url, { method: "GET", headers, signal });
    if (!res.ok) {
      const detail = (await res.text().catch(() => "")) || res.statusText || "Request failed";
      throw new ApiError(res.status, detail);
    }
    return res.text();
  }

  downloadDeckPptx(kb: string, name: string, signal?: AbortSignal): Promise<Blob> {
    return this.downloadOfficeFile(`/api/v1/deck/${encodeURIComponent(name)}/pptx`, { kb }, signal);
  }

  listSkills(kb: string): Promise<SkillListResponse> {
    return this.request<SkillListResponse>("GET", "/api/v1/skill", { query: { kb } });
  }

  getSkillContent(kb: string, name: string): Promise<{ name: string; content: string }> {
    return this.request<{ name: string; content: string }>(
      "GET",
      `/api/v1/skill/${encodeURIComponent(name)}`,
      { query: { kb } },
    );
  }

  async downloadSkillArchive(kb: string, name: string, signal?: AbortSignal): Promise<Blob> {
    const conn = await this.waitForReadyConnection(signal);
    const base = conn.baseUrl.replace(/\/+$/, "");
    const search = new URLSearchParams({ kb });
    const url = `${base}/api/v1/skill/${encodeURIComponent(name)}/archive?${search.toString()}`;
    const headers: Record<string, string> = { Accept: "application/zip" };
    if (conn.token) {
      headers.Authorization = `Bearer ${conn.token}`;
    }
    const res = await this.fetchImpl(url, { method: "GET", headers, signal });
    if (!res.ok) {
      const detail = (await res.text().catch(() => "")) || res.statusText || "Request failed";
      throw new ApiError(res.status, detail);
    }
    return res.blob();
  }

  createSkill(payload: {
    kb: string;
    name: string;
    intent: string;
    replace?: boolean;
  }): Promise<SkillResponse> {
    return this.request<SkillResponse>("POST", "/api/v1/skill", {
      body: { ...payload, stream: false },
    });
  }

  /* ==================== Studio DOCX Document Generator ==================== */

  listDocxTemplates(kb: string): Promise<{ templates: DocxTemplateItem[] }> {
    return this.request<{ templates: DocxTemplateItem[] }>("GET", "/api/v1/docx/templates", {
      query: { kb },
    });
  }

  async uploadDocxTemplate(payload: {
    kb: string;
    file: File;
    name?: string;
    template_id?: string;
  }): Promise<{ template: DocxTemplateItem }> {
    const conn = await this.waitForReadyConnection();
    const base = conn.baseUrl.replace(/\/+$/, "");
    const form = new FormData();
    form.append("kb", payload.kb);
    if (payload.name) form.append("name", payload.name);
    if (payload.template_id) form.append("template_id", payload.template_id);
    form.append("file", payload.file);

    const headers: Record<string, string> = { Accept: "application/json" };
    if (conn.token) {
      headers.Authorization = `Bearer ${conn.token}`;
    }
    const res = await this.fetchImpl(`${base}/api/v1/docx/templates`, {
      method: "POST",
      headers,
      body: form,
    });
    if (!res.ok) {
      let detail = res.statusText || "Upload failed";
      try {
        const errJson = (await res.json()) as { detail?: string };
        if (typeof errJson.detail === "string") detail = errJson.detail;
      } catch {
        // ignore
      }
      throw new ApiError(res.status, detail);
    }
    return (await res.json()) as { template: DocxTemplateItem };
  }

  deleteDocxTemplate(kb: string, templateId: string): Promise<{ deleted: boolean; id: string }> {
    return this.request<{ deleted: boolean; id: string }>(
      "DELETE",
      `/api/v1/docx/templates/${encodeURIComponent(templateId)}`,
      { query: { kb } },
    );
  }

  listDocxDocuments(kb: string): Promise<{ documents: DocxDocumentItem[] }> {
    return this.request<{ documents: DocxDocumentItem[] }>("GET", "/api/v1/docx/documents", {
      query: { kb },
    });
  }

  generateDocxDocument(payload: {
    kb: string;
    name: string;
    intent: string;
    template_id?: string | null;
    replace?: boolean;
  }): Promise<{ status: string; document: DocxDocumentPreview }> {
    return this.request<{ status: string; document: DocxDocumentPreview }>(
      "POST",
      "/api/v1/docx/generate",
      { body: payload },
    );
  }

  getDocxPreview(kb: string, name: string): Promise<DocxDocumentPreview> {
    return this.request<DocxDocumentPreview>(
      "GET",
      `/api/v1/docx/documents/${encodeURIComponent(name)}/preview`,
      { query: { kb } },
    );
  }

  downloadDocxDocument(
    kb: string, name: string, contentVersion: string, signal?: AbortSignal,
  ): Promise<Blob> {
    return this.downloadOfficeFile(
      `/api/v1/docx/documents/${encodeURIComponent(name)}/download`,
      { kb, content_version: contentVersion },
      signal,
    );
  }

  private async downloadOfficeFile(
    path: string, query: Record<string, string>, signal?: AbortSignal,
  ): Promise<Blob> {
    const conn = await this.waitForReadyConnection(signal);
    const base = conn.baseUrl.replace(/\/+$/, "");
    const url = `${base}${path}?${new URLSearchParams(query)}`;
    const headers: Record<string, string> = {};
    if (conn.token) {
      headers.Authorization = `Bearer ${conn.token}`;
    }
    const res = await this.fetchImpl(url, { method: "GET", headers, signal });
    if (!res.ok) {
      const error = await res.json().catch(() => null);
      const detail = typeof error?.detail === "string"
        ? error.detail
        : res.statusText || "Download failed";
      throw new ApiError(res.status, detail);
    }
    return res.blob();
  }

  /* ==================== Settings, Validation Policy & Parsers ==================== */

  getGlobalConfig(): Promise<GlobalConfigResponse> {
    return this.request<GlobalConfigResponse>("GET", "/api/v1/config");
  }

  patchGlobalConfig(payload: {
    config?: Record<string, unknown>;
    api_key?: string | null;
    openai_api_base?: string | null;
    ocr_api_key?: string | null;
    vision_api_key?: string | null;
    kb_root?: string | null;
  }): Promise<GlobalConfigResponse> {
    return this.request<GlobalConfigResponse>("PATCH", "/api/v1/config", { body: payload });
  }

  getKbConfig(kb: string): Promise<KbConfigResponse> {
    return this.request<KbConfigResponse>("GET", "/api/v1/kb/config", { query: { kb } });
  }

  patchKbConfig(payload: {
    kb: string;
    config?: Record<string, unknown>;
    api_key?: string | null;
    openai_api_base?: string | null;
    ocr_api_key?: string | null;
    vision_api_key?: string | null;
  }): Promise<KbConfigResponse> {
    return this.request<KbConfigResponse>("PATCH", "/api/v1/kb/config", { body: payload });
  }

  getValidationSettings(kb?: string): Promise<ValidationSettingsResponse> {
    return this.request<ValidationSettingsResponse>("GET", "/api/v1/settings/validation", {
      query: { kb },
    });
  }

  updateValidationSettings(payload: {
    kb?: string;
    mode?: ValidationMode;
    allow_partial_publish?: boolean;
    enable_llm_link_disambiguation?: boolean;
  }): Promise<ValidationSettingsResponse> {
    return this.request<ValidationSettingsResponse>("PUT", "/api/v1/settings/validation", {
      body: payload,
    });
  }

  getConnectionStatus(kb?: string): Promise<ConnectionStateResponse> {
    return this.request<ConnectionStateResponse>("GET", "/api/v1/connections/status", {
      query: { kb },
    });
  }

  listConnectionTemplates(): Promise<{ templates: ConnectionTemplate[] }> {
    return this.request<{ templates: ConnectionTemplate[] }>(
      "GET",
      "/api/v1/connections/templates",
    );
  }

  testModelConnection(payload?: {
    kb?: string;
    timeout?: number;
    model?: string;
    api_key?: string;
    api_base?: string;
    provider_id?: string;
    api_protocol?: ApiProtocol;
  }): Promise<ConnectionStateResponse> {
    return this.request<ConnectionStateResponse>("POST", "/api/v1/connections/test", {
      body: payload ?? {},
    });
  }

  listParserProviders(kb?: string): Promise<ParserProvidersResponse> {
    return this.request<ParserProvidersResponse>("GET", "/api/v1/parsers/providers", {
      query: { kb },
    });
  }

  probeParser(
    providerId: string,
    config?: Partial<ParserConfig> & { kb?: string },
  ): Promise<ParserProviderStatus> {
    return this.request<ParserProviderStatus>("POST", "/api/v1/parsers/probe", {
      body: { ...(config ?? {}), provider_id: providerId },
    });
  }

  updateParserProviders(payload: {
    kb?: string;
    parser_provider?: string;
    providers?: Record<string, Partial<ParserConfig>>;
  }): Promise<ParserProvidersResponse> {
    return this.request<ParserProvidersResponse>("PUT", "/api/v1/parsers/providers", {
      body: payload,
    });
  }

  /* ==================== Recognition Setup (Local RapidOCR / PaddleOCR / Vision) ==================== */

  getLocalOcrStatus(): Promise<LocalOcrStatusResponse> {
    return this.request<LocalOcrStatusResponse>("GET", "/api/v1/recognition/local-ocr/status");
  }

  installLocalOcr(payload?: { wheelhouse?: string }): Promise<LocalOcrStatusResponse> {
    return this.request<LocalOcrStatusResponse>("POST", "/api/v1/recognition/local-ocr/install", {
      body: payload ?? {},
    });
  }

  importLocalOcrPackage(packagePath: string): Promise<LocalOcrStatusResponse> {
    return this.request<LocalOcrStatusResponse>("POST", "/api/v1/recognition/local-ocr/import", {
      body: { package_path: packagePath },
    });
  }

  exportLocalOcrPackage(destinationPath: string): Promise<LocalOcrExportResponse> {
    return this.request<LocalOcrExportResponse>("POST", "/api/v1/recognition/local-ocr/export", {
      body: { destination_path: destinationPath },
    });
  }

  testPaddleOcrConnection(payload: {
    kb?: string;
    endpoint?: string;
    api_key?: string;
    model?: string;
  }): Promise<PaddleOcrTestResponse> {
    return this.request<PaddleOcrTestResponse>("POST", "/api/v1/recognition/ocr/test", {
      body: payload,
    });
  }

  testVisionConnection(payload: {
    kb?: string;
    source: "reuse_main" | "dedicated";
    model?: string;
    endpoint?: string;
    api_key?: string;
  }): Promise<VisionTestResponse> {
    return this.request<VisionTestResponse>("POST", "/api/v1/recognition/vision/test", {
      body: payload,
    });
  }
}

export const apiClient = new UltraKbClient();
