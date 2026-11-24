import { resolveSidecarConnection, restartSidecarHost } from "./tauriBridge";
import type {
  ChatResponse,
  ChatSessionListResponse,
  ChatSessionLoadResponse,
  ConnectionStateResponse,
  ConnectionTemplate,
  DeckListResponse,
  DeckResponse,
  DocumentSourceResponse,
  GlobalConfigResponse,
  GraphResponse,
  HealthResponse,
  ImportLocalRequest,
  ImportLocalResponse,
  InitResponse,
  KbConfigResponse,
  KbIntegrityReport,
  KbListResponse,
  KbRecoverResponse,
  LintResponse,
  ListResponse,
  PageEditResponse,
  PageLinksResponse,
  PageResponse,
  ParserConfig,
  ParserProviderStatus,
  ParserProvidersResponse,
  RetrySourcePagesResponse,
  RetryTaskResponse,
  RuntimeTaskDetail,
  RuntimeTaskUnit,
  SidecarConnection,
  SkillListResponse,
  SkillResponse,
  SourceDiagnosticsResponse,
  StatusResponse,
  ValidationMode,
  ValidationSettingsResponse,
  WatchStatusResponse,
} from "./types";

function normalizeRuntimeTask(raw: Record<string, unknown>): RuntimeTaskDetail {
  const taskId = String(raw.task_id ?? raw.id ?? "");
  const kbDir = typeof raw.kb_dir === "string" ? raw.kb_dir : "";
  const kb =
    typeof raw.kb === "string" && raw.kb
      ? raw.kb
      : kbDir.split(/[\\/]/).filter(Boolean).pop() ?? kbDir;
  const kind = String(raw.kind ?? raw.operation ?? "import");
  const status = String(raw.status ?? raw.state ?? "queued");
  const units: RuntimeTaskUnit[] = Array.isArray(raw.units)
    ? (raw.units as RuntimeTaskUnit[])
    : [];
  return {
    task_id: taskId,
    kb,
    kind,
    status,
    created_at:
      typeof raw.created_at === "string"
        ? raw.created_at
        : typeof raw.started_at === "string"
          ? raw.started_at
          : undefined,
    updated_at: typeof raw.updated_at === "string" ? raw.updated_at : undefined,
    progress: (raw.progress as RuntimeTaskDetail["progress"]) ?? null,
    usage: (raw.usage as RuntimeTaskDetail["usage"]) ?? null,
    units,
    summary: (raw.summary as RuntimeTaskDetail["summary"]) ?? undefined,
  };
}

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(`HTTP ${status}: ${detail}`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export interface ClientOptions {
  connectionProvider?: () => Promise<SidecarConnection>;
  fetchImpl?: typeof fetch;
}

export class UltraKbClient {
  private connection: SidecarConnection | null = null;
  private readonly connectionProvider: () => Promise<SidecarConnection>;
  private readonly fetchImpl: typeof fetch;

  constructor(options: ClientOptions = {}) {
    this.connectionProvider = options.connectionProvider ?? resolveSidecarConnection;
    this.fetchImpl = options.fetchImpl ?? ((...args) => fetch(...args));
  }

  async ensureConnection(forceRefresh = false): Promise<SidecarConnection> {
    if (!this.connection || forceRefresh) {
      this.connection = await this.connectionProvider();
    }
    return this.connection;
  }

  getCachedConnection(): SidecarConnection | null {
    return this.connection;
  }

  setConnection(conn: SidecarConnection): void {
    this.connection = conn;
  }

  async restartSidecar(): Promise<SidecarConnection> {
    const conn = await restartSidecarHost();
    this.connection = conn;
    return conn;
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
    const conn = await this.ensureConnection();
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
        const errJson = (await res.json()) as { detail?: unknown; message?: unknown };
        if (typeof errJson.detail === "string") {
          detail = errJson.detail;
        } else if (typeof errJson.message === "string") {
          detail = errJson.message;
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

  initKb(payload: {
    kb: string;
    path?: string | null;
    model?: string | null;
    api_key?: string | null;
    openai_api_base?: string | null;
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

  diagnoseKb(kb: string): Promise<KbIntegrityReport> {
    return this.request<KbIntegrityReport>("POST", "/api/v1/admin/kb/diagnose", {
      body: { kb },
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
      view_id?: string | null;
      retry_failed_response?: boolean;
      full_source?: boolean;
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
      mode: raw.mode === "refresh_pages" ? "refresh_pages" : "retry_source",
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
  }): Promise<ChatResponse> {
    return this.request<ChatResponse>("POST", "/api/v1/chat", {
      body: { ...payload, stream: false },
    });
  }

  /**
   * Stream chat over SSE via POST /api/v1/chat with stream: true.
   */
  async streamChat(
    payload: { kb: string; message: string; session_id?: string | null },
    handlers: {
      onDelta: (chunk: string) => void;
      onToolCall?: (name: string, args?: string) => void;
      onFinal?: (data: Partial<ChatResponse>) => void;
      signal?: AbortSignal;
    },
  ): Promise<void> {
    const conn = await this.ensureConnection();
    const url = `${conn.baseUrl.replace(/\/+$/, "")}/api/v1/chat`;
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    };
    if (conn.token) {
      headers.Authorization = `Bearer ${conn.token}`;
    }

    const res = await this.fetchImpl(url, {
      method: "POST",
      headers,
      body: JSON.stringify({ ...payload, stream: true }),
      signal: handlers.signal,
    });

    if (!res.ok) {
      const text = await res.text().catch(() => res.statusText);
      throw new ApiError(res.status, text);
    }

    const contentType = res.headers.get("content-type") ?? "";
    if (contentType.includes("application/json")) {
      const json = (await res.json()) as ChatResponse;
      handlers.onDelta(json.answer);
      handlers.onFinal?.(json);
      return;
    }

    if (!res.body) {
      return;
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split("\n\n");
      buffer = frames.pop() ?? "";

      for (const frame of frames) {
        const lines = frame.split("\n");
        let eventName = "";
        const dataLines: string[] = [];
        for (const line of lines) {
          if (line.startsWith("event:")) eventName = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
        }
        if (!dataLines.length) continue;
        const raw = dataLines.join("\n");
        if (raw === "[DONE]") continue;
        try {
          const parsed = JSON.parse(raw) as Record<string, unknown>;
          const type = (parsed.type as string) || eventName;
          if (type === "delta" || type === "chat.delta" || typeof parsed.delta === "string") {
            const text =
              (parsed.delta as string) ??
              (parsed.text as string) ??
              (parsed.message as string) ??
              "";
            if (text) handlers.onDelta(text);
          } else if (type === "tool" || type === "chat.tool_call" || typeof parsed.name === "string") {
            handlers.onToolCall?.(
              String(parsed.name ?? "tool"),
              typeof parsed.arguments === "string"
                ? parsed.arguments
                : parsed.arguments
                  ? JSON.stringify(parsed.arguments)
                  : undefined,
            );
          } else if (type === "done" || type === "chat.final" || typeof parsed.answer === "string") {
            handlers.onFinal?.(parsed as Partial<ChatResponse>);
          }
        } catch {
          handlers.onDelta(raw);
        }
      }
    }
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
    replace?: boolean;
  }): Promise<DeckResponse> {
    return this.request<DeckResponse>("POST", "/api/v1/deck", {
      body: { ...payload, stream: false },
    });
  }

  listSkills(kb: string): Promise<SkillListResponse> {
    return this.request<SkillListResponse>("GET", "/api/v1/skill", { query: { kb } });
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

  /* ==================== Settings, Validation Policy & Parsers ==================== */

  getGlobalConfig(): Promise<GlobalConfigResponse> {
    return this.request<GlobalConfigResponse>("GET", "/api/v1/config");
  }

  patchGlobalConfig(payload: {
    config?: Record<string, unknown>;
    api_key?: string | null;
    openai_api_base?: string | null;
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
}

export const apiClient = new UltraKbClient();
