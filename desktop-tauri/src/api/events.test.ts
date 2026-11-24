import { describe, expect, it, vi } from "vitest";
import { UltraKbClient } from "./client";
import { parseSseFrames, RuntimeEventStream } from "./events";
import { RUNTIME_EVENT_SCHEMA, type RuntimeEvent, type SidecarConnection } from "./types";

function makeStreamBody(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
}

function makeConnection(): SidecarConnection {
  return {
    baseUrl: "http://127.0.0.1:9911",
    token: "tok-256bit-test",
    port: 9911,
    pid: 1234,
    version: "2.0.0",
    devMode: true,
    online: true,
  };
}

describe("parseSseFrames", () => {
  it("parses complete frames and keeps partial trailing buffer", () => {
    const raw =
      `: heartbeat\n\n` +
      `id: 11\nevent: unit.stage\ndata: {"schema":"ultrakb.runtime.event.v1","seq":11}\n\n` +
      `id: 12\nevent: unit.finished\ndata: {"partial":`;

    const { frames, remainder } = parseSseFrames(raw);
    expect(frames).toHaveLength(1);
    expect(frames[0].id).toBe("11");
    expect(frames[0].event).toBe("unit.stage");
    expect(frames[0].data).toContain('"seq":11');
    expect(remainder).toContain("id: 12");
  });
});

describe("RuntimeEventStream", () => {
  it("resumes with Last-Event-ID on reconnect and reconciles on unit.finished and reconnect", async () => {
    const receivedEvents: RuntimeEvent[] = [];
    const reconciledTasks: string[] = [];
    const reconciledSources: string[] = [];
    const seenHeaders: Array<Record<string, string>> = [];

    let sseAttempt = 0;

    const fakeFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = (init?.headers ?? {}) as Record<string, string>;

      if (url.includes("/api/v1/runtime/events")) {
        seenHeaders.push({ ...headers });
        sseAttempt += 1;

        if (sseAttempt === 1) {
          const ev1: RuntimeEvent = {
            schema: RUNTIME_EVENT_SCHEMA,
            seq: 42,
            ts: "2026-11-24T10:00:00Z",
            type: "unit.finished",
            kb_id: "demo",
            task_id: "task-1",
            source_id: "src-1",
            status: "PARTIAL_PUBLISHED",
          };
          const frame = `id: 42\nevent: unit.finished\ndata: ${JSON.stringify(ev1)}\n\n`;
          return new Response(makeStreamBody([frame]), {
            status: 200,
            headers: { "Content-Type": "text/event-stream" },
          });
        }

        const ev2: RuntimeEvent = {
          schema: RUNTIME_EVENT_SCHEMA,
          seq: 43,
          ts: "2026-11-24T10:00:05Z",
          type: "unit.heartbeat",
          kb_id: "demo",
          task_id: "task-1",
          source_id: "src-1",
        };
        const frame2 = `id: 43\nevent: unit.heartbeat\ndata: ${JSON.stringify(ev2)}\n\n`;
        return new Response(makeStreamBody([frame2]), {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }

      if (url.includes("/api/v1/runtime/tasks/task-1")) {
        return new Response(
          JSON.stringify({
            task_id: "task-1",
            kb: "demo",
            kind: "import",
            status: "partial",
            units: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.includes("/api/v1/runtime/sources/src-1/diagnostics")) {
        return new Response(
          JSON.stringify({
            kb: "demo",
            source_id: "src-1",
            diagnostics: [],
            deferred_pages: [
              {
                page_path: "concepts/attention.md",
                reason: "LLM 输出截断，已转入待补队列",
                recoverable: true,
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      return new Response("not found", { status: 404 });
    });

    const client = new UltraKbClient({
      connectionProvider: async () => makeConnection(),
      fetchImpl: fakeFetch as unknown as typeof fetch,
    });

    const stream = new RuntimeEventStream({
      client,
      fetchImpl: fakeFetch as unknown as typeof fetch,
      baseReconnectMs: 15,
      maxReconnectMs: 30,
      callbacks: {
        onEvent: (ev) => receivedEvents.push(ev),
        onTaskReconciled: (t) => reconciledTasks.push(t.task_id),
        onSourceDiagnosticsReconciled: (d) => reconciledSources.push(d.source_id),
        getTrackedTaskIds: () => ["task-1"],
        getTrackedSourceIds: () => ["src-1"],
        getActiveKb: () => "demo",
      },
    });

    stream.start();

    await vi.waitFor(
      () => {
        expect(sseAttempt).toBeGreaterThanOrEqual(2);
        expect(receivedEvents.length).toBeGreaterThanOrEqual(2);
      },
      { timeout: 2000 },
    );

    stream.stop();

    // First connection has Bearer token and no Last-Event-ID
    expect(seenHeaders[0].Authorization).toBe("Bearer tok-256bit-test");
    expect(seenHeaders[0]["Last-Event-ID"]).toBeUndefined();

    // Reconnect sends Last-Event-ID: 42
    expect(seenHeaders[1]["Last-Event-ID"]).toBe("42");
    expect(stream.getLastEventId()).toBe(43);

    // Reconciliation ran for both unit.finished AND reconnect
    expect(reconciledTasks.length).toBeGreaterThanOrEqual(2);
    expect(reconciledSources.length).toBeGreaterThanOrEqual(2);
  });
});
