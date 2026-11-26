import { describe, expect, it, vi } from "vitest";
import { inferKbNameFromPath, sanitizeKbName } from "../utils/kbName";
import { formatModShortcut } from "../utils/shortcuts";
import {
  ApiError,
  formatFriendlyError,
  normalizeCitationReferences,
  normalizeRuntimeTask,
  UltraKbClient,
} from "./client";
import type { SidecarConnection } from "./types";

const mockConn: SidecarConnection = {
  baseUrl: "http://127.0.0.1:9123",
  token: "test-secret-token",
  port: 9123,
  pid: 555,
  version: "2.0.0",
  devMode: true,
  online: true,
};

describe("UltraKbClient", () => {
  it("injects Authorization Bearer header and sends JSON payloads", async () => {
    const calls: Array<{ url: string; method?: string; auth?: string; body?: string }> = [];
    const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const headers = (init?.headers ?? {}) as Record<string, string>;
      calls.push({
        url: String(input),
        method: init?.method,
        auth: headers.Authorization,
        body: typeof init?.body === "string" ? init.body : undefined,
      });
      return new Response(
        JSON.stringify({
          task_id: "task-99",
          kb: "research",
          kb_dir: "/tmp/research",
          submitted_count: 2,
          skipped_paths: [],
          task: {
            id: "task-99",
            kb_dir: "/tmp/research",
            operation: "ImportFile",
            state: "queued",
            stage: "queued",
            total: 2,
            results: [],
          },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });

    const client = new UltraKbClient({
      connectionProvider: async () => mockConn,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    const res = await client.importLocal({
      kb: "research",
      paths: ["/docs/a.pdf", "/docs/b.md"],
      validation_mode: "lenient",
    });

    expect(res.task_id).toBe("task-99");
    expect(res.submitted_count).toBe(2);
    expect(res.task.status).toBe("queued");
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe("http://127.0.0.1:9123/api/v1/runtime/tasks/import-local");
    expect(calls[0].auth).toBe("Bearer test-secret-token");
    expect(calls[0].body).toContain('"validation_mode":"lenient"');
  });

  it("throws typed ApiError on 409 optimistic locking conflict", async () => {
    const fetchImpl = vi.fn(async () => {
      return new Response(JSON.stringify({ detail: "Public knowledge or page version changed" }), {
        status: 409,
        headers: { "Content-Type": "application/json" },
      });
    });

    const client = new UltraKbClient({
      connectionProvider: async () => mockConn,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await expect(
      client.savePage({
        kb: "research",
        path: "concepts/rag",
        content: "# updated",
        publication_id: "pub-1",
        version: "v1",
      }),
    ).rejects.toMatchObject({
      name: "ApiError",
      status: 409,
      detail: "Public knowledge or page version changed",
    } satisfies Partial<ApiError>);
  });

  it("parses SSE delta and tool call frames in streamChat", async () => {
    const encoder = new TextEncoder();
    const sse =
      `event: chat.tool_call\ndata: {"type":"chat.tool_call","name":"search_wiki","arguments":"{\\"q\\":\\"rag\\"}"}\n\n` +
      `event: chat.delta\ndata: {"type":"chat.delta","delta":"Hello "}\n\n` +
      `event: chat.delta\ndata: {"type":"chat.delta","delta":"UltraKB"}\n\n` +
      `event: chat.final\ndata: {"type":"chat.final","session_id":"sess-1","answer_outcome":"answered"}\n\n`;

    const fetchImpl = vi.fn(async () => {
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(encoder.encode(sse));
          controller.close();
        },
      });
      return new Response(body, {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      });
    });

    const client = new UltraKbClient({
      connectionProvider: async () => mockConn,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    let answer = "";
    const tools: string[] = [];
    let finalSession = "";

    await client.streamChat(
      { kb: "research", message: "what is rag?" },
      {
        onDelta: (chunk) => {
          answer += chunk;
        },
        onToolCall: (name) => tools.push(name),
        onFinal: (data) => {
          finalSession = data.session_id ?? "";
        },
      },
    );

    expect(answer).toBe("Hello UltraKB");
    expect(tools).toEqual(["search_wiki"]);
    expect(finalSession).toBe("sess-1");
  });

  it("calls canonical Sidecar routes for validation settings, parsers, templates and KB recovery", async () => {
    const calls: Array<{ url: string; method?: string; body?: string }> = [];
    const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calls.push({
        url,
        method: init?.method,
        body: typeof init?.body === "string" ? init.body : undefined,
      });
      if (url.includes("/api/v1/settings/validation")) {
        return new Response(
          JSON.stringify({
            kb: "demo",
            mode: "strict",
            source: "kb",
            policy: {
              mode: "strict",
              allow_partial_publish: false,
              enable_llm_link_disambiguation: true,
              conservative_context_window: 65536,
              input_changed_retries: 0,
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/parsers/providers")) {
        return new Response(
          JSON.stringify({ kb: "demo", active_provider: "builtin_light", providers: [] }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/parsers/probe")) {
        return new Response(
          JSON.stringify({
            provider_id: "builtin_light",
            available: true,
            health: "available",
            capabilities: {
              provider_id: "builtin_light",
              extensions: [".pdf"],
              supports_layout_pdf: true,
              supports_ocr: false,
              requires_network: false,
              display_name: "Built-in",
              priority: 100,
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/connections/templates")) {
        return new Response(JSON.stringify({ templates: [] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("/api/v1/admin/kb/recover")) {
        return new Response(
          JSON.stringify({
            kb_dir: "/tmp/demo",
            recovered: true,
            wal_shm_rebuilt: true,
            messages: ["ok"],
            issues: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
    });

    const client = new UltraKbClient({
      connectionProvider: async () => mockConn,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    const v = await client.updateValidationSettings({ kb: "demo", mode: "strict" });
    expect(v.mode).toBe("strict");
    expect(v.policy.allow_partial_publish).toBe(false);

    const p = await client.listParserProviders("demo");
    expect(p.active_provider).toBe("builtin_light");

    const probed = await client.probeParser("builtin_light", { kb: "demo" });
    expect(probed.available).toBe(true);

    await client.listConnectionTemplates();
    const rec = await client.recoverKb({ kb: "demo" });
    expect(rec.recovered).toBe(true);

    expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual([
      "PUT http://127.0.0.1:9123/api/v1/settings/validation",
      "GET http://127.0.0.1:9123/api/v1/parsers/providers?kb=demo",
      "POST http://127.0.0.1:9123/api/v1/parsers/probe",
      "GET http://127.0.0.1:9123/api/v1/connections/templates",
      "POST http://127.0.0.1:9123/api/v1/admin/kb/recover",
    ]);
  });

  it("normalizes backend task `results` (preferring results over units) and maps UnitResult fields", () => {
    const task = normalizeRuntimeTask({
      id: "task-abc123",
      kb_dir: "/workspace/my-kb",
      operation: "ImportFile",
      state: "partial",
      stage: "compiling",
      total: 2,
      succeeded: 1,
      failed: 1,
      results: [
        {
          status: "completed",
          resources: ["sources/attention.pdf"],
          quality: [],
          import_units: [
            {
              unit_id: "src-att-1",
              name: "attention.pdf",
              status: "completed",
              completed_stages: ["converting", "indexing", "compiling"],
            },
          ],
        },
        {
          source_id: "src-err-2",
          label: "broken.docx",
          status: "failed",
          stage: "parsing",
          error: "Unsupported legacy binary format",
        },
      ],
    });

    expect(task.task_id).toBe("task-abc123");
    expect(task.kb).toBe("my-kb");
    expect(task.status).toBe("partial");
    expect(task.units).toHaveLength(2);
    expect(task.units[0]).toMatchObject({
      source_id: "src-att-1",
      name: "attention.pdf",
      status: "SUCCEEDED",
      stage: "compiling_pages",
      input_path: "sources/attention.pdf",
    });
    expect(task.units[1]).toMatchObject({
      source_id: "src-err-2",
      name: "broken.docx",
      status: "FAILED",
      stage: "parsing",
      message: "Unsupported legacy binary format",
    });

    // Backward-compatible fallback to `units` when `results` is absent
    const legacyTask = normalizeRuntimeTask({
      task_id: "task-legacy",
      kb: "demo",
      status: "running",
      units: [{ source_id: "s-1", name: "a.md", status: "RUNNING", stage: "indexing" }],
    });
    expect(legacyTask.units).toHaveLength(1);
    expect(legacyTask.units[0].source_id).toBe("s-1");
    expect(legacyTask.units[0].status).toBe("RUNNING");
  });

  it("streamChat parses CRLF (\\r\\n) and chunk-split SSE frames via shared parseSseFrames", async () => {
    const encoder = new TextEncoder();
    const chunks = [
      `: keep-alive\r\n\r\nevent: chat.delta\r\ndata: {"type":"chat.delta","de`,
      `lta":"Chunk1 "}\r\n\r\nevent: chat.delta\r\ndata: {"type":"chat.delta","delta":"Chunk2"}\r\n\r\n`,
      `event: chat.final\r\ndata: {"type":"chat.final","session_id":"sess-crlf","answer_outcome":"answered"}\r\n\r\n`,
    ];

    const fetchImpl = vi.fn(async () => {
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          for (const chunk of chunks) {
            controller.enqueue(encoder.encode(chunk));
          }
          controller.close();
        },
      });
      return new Response(body, {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      });
    });

    const client = new UltraKbClient({
      connectionProvider: async () => mockConn,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    let answer = "";
    let finalOutcome = "";
    let finalSession = "";
    await client.streamChat(
      { kb: "demo", message: "test crlf" },
      {
        onDelta: (chunk) => {
          answer += chunk;
        },
        onFinal: (data) => {
          finalSession = data.session_id ?? "";
          finalOutcome = data.answer_outcome ?? "";
        },
      },
    );

    expect(answer).toBe("Chunk1 Chunk2");
    expect(finalSession).toBe("sess-crlf");
    expect(finalOutcome).toBe("answered");
  });

  it("calls admin citation verify and batch-remove preview endpoints", async () => {
    const calls: Array<{ url: string; method?: string; body?: string }> = [];
    const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calls.push({
        url,
        method: init?.method,
        body: typeof init?.body === "string" ? init.body : undefined,
      });
      if (url.includes("/api/v1/admin/citations/verify")) {
        return new Response(
          JSON.stringify({
            kb: "demo",
            content: "Verified excerpt text",
            note: "生成时原文版本",
            assets: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/admin/batch-remove/preview")) {
        return new Response(
          JSON.stringify({
            kb_dir: "/tmp/demo",
            view_id: "legacy",
            identities: [{ kind: "source", value: "src-1" }],
            names: ["doc1.pdf"],
            version: "v1",
            affected_pages: ["summaries/doc1.md"],
            lose_all_sources: ["summaries/doc1.md"],
            originals: ["raw/doc1.pdf"],
            retained: [],
            references_complete: true,
            keep_raw: false,
            keep_empty: false,
            encoded_preview: "{}",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
    });

    const client = new UltraKbClient({
      connectionProvider: async () => mockConn,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    const verified = await client.verifyCitation({
      kb: "demo",
      historical_unknown: true,
      reference: { path: "summaries/doc1.md", view_id: "legacy" },
    });
    expect(verified.content).toBe("Verified excerpt text");

    const preview = await client.previewBatchRemoval({
      kb: "demo",
      source_ids: ["src-1"],
    });
    expect(preview.lose_all_sources).toEqual(["summaries/doc1.md"]);

    expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual([
      "POST http://127.0.0.1:9123/api/v1/admin/citations/verify",
      "POST http://127.0.0.1:9123/api/v1/admin/batch-remove/preview",
    ]);
  });

  it("forwards structured focus and parses SSE final citation snapshots + draft connection test", async () => {
    const calls: Array<{ url: string; body?: string }> = [];
    const encoder = new TextEncoder();
    const sse =
      `event: final\ndata: {"type":"final","session_id":"sess-cit","answer":"See doc [1]","citations":[{"target":"sources/a.md","path":"sources/a.md","kind":"source","identity":"src-a","name":"a.pdf","returned":true,"publication_id":"pub-1","digest":"sha256-1"}]}\n\n`;

    const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calls.push({ url, body: typeof init?.body === "string" ? init.body : undefined });
      if (url.includes("/api/v1/chat")) {
        const body = new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(encoder.encode(sse));
            controller.close();
          },
        });
        return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
      }
      return new Response(
        JSON.stringify({
          kb: "demo",
          state: "passed",
          model: "deepseek/deepseek-chat",
          message: "ok",
          sources: {},
          capabilities: ["chat"],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });

    const client = new UltraKbClient({
      connectionProvider: async () => mockConn,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    let finalCitations: unknown = null;
    await client.streamChat(
      {
        kb: "demo",
        message: "核心结论是什么？",
        focus: { kind: "document", id: "src-a", label: "a.pdf", source_id: "src-a" },
      },
      {
        onDelta: () => {},
        onFinal: (data) => {
          finalCitations = data.citations;
        },
      },
    );

    expect(calls[0].body).toContain('"focus":{"kind":"document","id":"src-a"');
    const normalized = normalizeCitationReferences(finalCitations);
    expect(normalized).toHaveLength(1);
    expect(normalized[0]).toMatchObject({
      path: "sources/a.md",
      returned: true,
      publication_id: "pub-1",
      digest: "sha256-1",
    });

    await client.testModelConnection({
      kb: "demo",
      model: "deepseek/deepseek-chat",
      api_key: "sk-draft",
      api_base: "https://api.deepseek.com/v1",
    });
    expect(calls[1].body).toContain('"api_key":"sk-draft"');
    expect(calls[1].body).toContain('"api_base":"https://api.deepseek.com/v1"');

    // Cross-platform shortcuts & friendly error mapping
    expect(formatModShortcut("N", "macos")).toBe("⌘N");
    expect(formatModShortcut("N", "linux")).toBe("Ctrl+N");
    expect(formatModShortcut(",", "windows")).toBe("Ctrl+,");
    expect(formatFriendlyError(new ApiError(401, "Invalid API key"))).toMatchObject({
      action: "open_settings",
    });
    expect(formatFriendlyError(new TypeError("Failed to fetch"))).toMatchObject({
      action: "restart_sidecar",
    });
  });

  it("waits for deferred Sidecar initialization before firing HTTP requests and sanitizes KB names", async () => {
    const fetchCalls: string[] = [];
    const fetchImpl = vi.fn(async (input: RequestInfo | URL) => {
      fetchCalls.push(String(input));
      return new Response(JSON.stringify({ root: "/tmp/kbs", knowledge_bases: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    const initializingConn: SidecarConnection = {
      baseUrl: "http://127.0.0.1:0",
      token: "",
      port: 0,
      pid: 0,
      version: "initializing",
      devMode: false,
      online: false,
      statusMessage: "Sidecar 正在初始化...",
    };

    const client = new UltraKbClient({
      connectionProvider: async () => initializingConn,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    const pendingReq = client.listKbs();
    // Simulate Rust background thread emitting `sidecar://ready` shortly after launch
    setTimeout(() => {
      client.setConnection(mockConn);
    }, 25);

    const res = await pendingReq;
    expect(res.knowledge_bases).toEqual([]);
    expect(fetchCalls).toEqual(["http://127.0.0.1:9123/api/v1/kbs"]);

    // Offline sidecar settles immediately with actionable error instead of hitting :0
    const offlineClient = new UltraKbClient({
      connectionProvider: async () => ({
        ...initializingConn,
        version: "offline",
        statusMessage: "无法启动本地 Sidecar",
      }),
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    await expect(offlineClient.listKbs()).rejects.toThrow("无法启动本地 Sidecar");

    // Folder name sanitization for spaces, dots, and CJK paths
    expect(inferKbNameFromPath("/home/user/My Notes v2.0")).toBe("My-Notes-v2-0");
    expect(inferKbNameFromPath("/home/user/研究资料 2026")).toBe("研究资料-2026");
    expect(sanitizeKbName("   ...   ")).toBe("my-kb");
  });

  it("propagates SSE error events with code, handles tool_done without duplicating tool_call, and supports queued streams", async () => {
    const encoder = new TextEncoder();

    // 1. SSE `event: error` must throw instead of silently completing with blank content
    const errSse =
      `event: start\ndata: {"endpoint":"chat","session_id":"s-err"}\n\n` +
      `event: error\ndata: {"message":"StorageFormatError: Active WAL coordination is missing","status":"failed","code":"StorageFormatError"}\n\n` +
      `event: done\ndata: {}\n\n`;
    const errClient = new UltraKbClient({
      connectionProvider: async () => mockConn,
      fetchImpl: vi.fn(async () => {
        const body = new ReadableStream<Uint8Array>({
          start(c) {
            c.enqueue(encoder.encode(errSse));
            c.close();
          },
        });
        return new Response(body, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }) as unknown as typeof fetch,
    });

    const onError = vi.fn();
    await expect(
      errClient.streamChat(
        { kb: "demo", message: "hello" },
        { onDelta: () => {}, onError },
      ),
    ).rejects.toMatchObject({
      name: "ApiError",
      detail: "StorageFormatError: Active WAL coordination is missing",
      code: "StorageFormatError",
    });
    expect(onError).toHaveBeenCalledWith(
      "StorageFormatError: Active WAL coordination is missing",
      "StorageFormatError",
    );
    expect(
      formatFriendlyError(
        new ApiError(0, "StorageFormatError: Active WAL coordination is missing", "StorageFormatError"),
      ),
    ).toMatchObject({
      action: "repair_kb",
      actionLabel: "一键体检并恢复",
    });

    // 2. `progress`, `tool_call`, `tool_done` (must NOT duplicate onToolCall), and `final`
    const toolSse =
      `event: progress\ndata: {"stage":"preparing"}\n\n` +
      `event: tool_call\ndata: {"name":"search_wiki","arguments":"{\\"q\\":\\"x\\"}","tool_call_id":"tc-1"}\n\n` +
      `event: tool_done\ndata: {"name":"search_wiki","tool_call_id":"tc-1"}\n\n` +
      `event: delta\ndata: {"text":"Answer text"}\n\n` +
      `event: final\ndata: {"session_id":"s-ok","answer":"Answer text"}\n\n` +
      `event: done\ndata: {}\n\n`;
    const toolClient = new UltraKbClient({
      connectionProvider: async () => mockConn,
      fetchImpl: vi.fn(async () => {
        const body = new ReadableStream<Uint8Array>({
          start(c) {
            c.enqueue(encoder.encode(toolSse));
            c.close();
          },
        });
        return new Response(body, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }) as unknown as typeof fetch,
    });

    const stages: string[] = [];
    const calls: string[] = [];
    const dones: string[] = [];
    let text = "";
    await toolClient.streamChat(
      { kb: "demo", message: "hello" },
      {
        onStage: (s) => stages.push(s),
        onToolCall: (name) => calls.push(name),
        onToolDone: (name, id) => dones.push(`${name}:${id}`),
        onDelta: (chunk) => {
          text += chunk;
        },
      },
    );
    expect(stages).toEqual(["preparing"]);
    expect(calls).toEqual(["search_wiki"]);
    expect(dones).toEqual(["search_wiki:tc-1"]);
    expect(text).toBe("Answer text");

    // 3. `queued` event completes cleanly via onQueued without throwing empty_stream
    const queuedSse =
      `event: start\ndata: {"endpoint":"chat","session_id":"s-q","queued":true}\n\n` +
      `event: queued\ndata: {"status":"queued","session_id":"s-q","submission_id":"sub-q","message":"KB busy"}\n\n` +
      `event: done\ndata: {}\n\n`;
    const queuedClient = new UltraKbClient({
      connectionProvider: async () => mockConn,
      fetchImpl: vi.fn(async () => {
        const body = new ReadableStream<Uint8Array>({
          start(c) {
            c.enqueue(encoder.encode(queuedSse));
            c.close();
          },
        });
        return new Response(body, {
          status: 202,
          headers: { "Content-Type": "text/event-stream" },
        });
      }) as unknown as typeof fetch,
    });
    const onQueued = vi.fn();
    await queuedClient.streamChat(
      { kb: "demo", message: "queued msg" },
      { onDelta: () => {}, onQueued },
    );
    expect(onQueued).toHaveBeenCalledWith("KB busy", "s-q", "sub-q");
  });
});
