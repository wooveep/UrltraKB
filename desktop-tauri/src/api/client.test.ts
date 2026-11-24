import { describe, expect, it, vi } from "vitest";
import { ApiError, UltraKbClient } from "./client";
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
});
