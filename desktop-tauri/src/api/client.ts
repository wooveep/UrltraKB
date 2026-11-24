import { resolveSidecarConnection, restartSidecarHost } from "./tauriBridge";
import type {
  ChatResponse,
  ChatSessionListResponse,
  ChatSessionLoadResponse,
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
  LintResponse,
  ListResponse,
  ModelPreset,
  ModelProbeResult,
  PageEditResponse,
  PageLinksResponse,
  PageResponse,
  ParserConfig,
  ParserProviderStatus,
  RuntimeTaskDetail,
  SidecarConnection,
  SkillListResponse,
  SkillResponse,
  SourceDiagnosticsResponse,
  StatusResponse,
  ValidationMode,
  ValidationPolicy,
  WatchStatusResponse,
} from "./types";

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

  repairKb(kb: string): Promise<{ repaired: boolean; message: string }> {
    return this.request("POST", "/api/v1/admin/kb/repair", { body: { kb } });
  }

  /* ==================== Runtime Tasks & Resilient Ingest ==================== */

  importLocal(payload: ImportLocalRequest): Promise<ImportLocalResponse> {
    return this.request<ImportLocalResponse>("POST", "/api/v1/runtime/tasks/import-local", {
      body: payload,
    });
  }

  listRuntimeTasks(kb?: string): Promise<{ tasks: RuntimeTaskDetail[] }> {
    return this.request<{ tasks: RuntimeTaskDetail[] }>("GET", "/api/v1/runtime/tasks", {
      query: { kb },
    });
  }

  getRuntimeTask(taskId: string, kb?: string): Promise<RuntimeTaskDetail> {
    return this.request<RuntimeTaskDetail>(
      "GET",
      `/api/v1/runtime/tasks/${encodeURIComponent(taskId)}`,
      { query: { kb } },
    );
  }

  stopRuntimeTask(taskId: string): Promise<{ status: string }> {
    return this.request("POST", `/api/v1/runtime/tasks/${encodeURIComponent(taskId)}/stop`, {
      body: {},
    });
  }

  retryRuntimeTask(
    taskId: string,
    payload: { kb: string; source_ids?: string[] },
  ): Promise<ImportLocalResponse> {
    return this.request<ImportLocalResponse>(
      "POST",
      `/api/v1/runtime/tasks/${encodeURIComponent(taskId)}/retry`,
      { body: payload },
    );
  }

  retrySourcePages(
    sourceId: string,
    payload: { kb: string; page_paths?: string[] },
  ): Promise<ImportLocalResponse> {
    return this.request<ImportLocalResponse>(
      "POST",
      `/api/v1/runtime/sources/${encodeURIComponent(sourceId)}/retry-pages`,
      { body: payload },
    );
  }

  getSourceDiagnostics(sourceId: string, kb?: string): Promise<SourceDiagnosticsResponse> {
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

  getValidationPolicy(kb?: string): Promise<ValidationPolicy> {
    return this.request<ValidationPolicy>("GET", "/api/v1/connections/validation-policy", {
      query: { kb },
    });
  }

  updateValidationPolicy(payload: {
    kb?: string;
    mode: ValidationMode;
    allow_partial_publish?: boolean;
    enable_llm_link_disambiguation?: boolean;
  }): Promise<ValidationPolicy> {
    return this.request<ValidationPolicy>("PATCH", "/api/v1/connections/validation-policy", {
      body: payload,
    });
  }

  listModelPresets(): Promise<{ presets: ModelPreset[] }> {
    return this.request<{ presets: ModelPreset[] }>("GET", "/api/v1/connections/presets");
  }

  testModelConnection(payload: {
    model: string;
    api_key?: string;
    openai_api_base?: string | null;
    kb?: string;
  }): Promise<ModelProbeResult> {
    return this.request<ModelProbeResult>("POST", "/api/v1/connections/test-model", {
      body: payload,
    });
  }

  listParsers(): Promise<{ parsers: ParserProviderStatus[] }> {
    return this.request<{ parsers: ParserProviderStatus[] }>("GET", "/api/v1/connections/parsers");
  }

  probeParser(providerId: string, config?: Partial<ParserConfig>): Promise<ParserProviderStatus> {
    return this.request<ParserProviderStatus>(
      "POST",
      `/api/v1/connections/parsers/${encodeURIComponent(providerId)}/probe`,
      { body: config ?? {} },
    );
  }

  updateParserConfig(providerId: string, config: Partial<ParserConfig>): Promise<ParserProviderStatus> {
    return this.request<ParserProviderStatus>(
      "PATCH",
      `/api/v1/connections/parsers/${encodeURIComponent(providerId)}`,
      { body: config },
    );
  }
}

export const apiClient = new UltraKbClient();
