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
  it("uses the task receipt's KB alias when a replayed event has a directory name", async () => {
    const queriedKbs: Array<string | null> = [];
    const fakeFetch: typeof fetch = async (input) => {
      const url = new URL(String(input));
      if (url.pathname.endsWith("/tasks/task-1")) {
        return Response.json({ id: "task-1", kb: "registered-alias", kb_dir: "/data/disk-dir" });
      }
      queriedKbs.push(url.searchParams.get("kb"));
      return Response.json({
        kb: "registered-alias", source_id: "source-1", diagnostics: [], deferred_pages: [],
      });
    };
    const client = new UltraKbClient({
      connectionProvider: async () => makeConnection(),
      fetchImpl: fakeFetch,
    });
    const stream = new RuntimeEventStream({ client, callbacks: { onEvent: () => {} } });

    await stream.reconcileFinishedUnit("task-1", "source-1", "disk-dir");

    expect(queriedKbs).toEqual(["registered-alias"]);
  });

  it("refreshes a stale connection and starts a fresh cursor even if the ready event is missed", async () => {
    const first = makeConnection();
    const restarted = {
      ...first, pid: first.pid + 1, port: 9912, baseUrl: "http://127.0.0.1:9912", token: "new",
    };
    let current = first;
    const received: number[] = [];
    const replayHeaders: Array<string | null> = [];
    const fakeFetch: typeof fetch = async (url, init) => {
      replayHeaders.push(new Headers(init?.headers).get("Last-Event-ID"));
      const seq = String(url).startsWith(first.baseUrl) ? 42 : 1;
      const event = { schema: RUNTIME_EVENT_SCHEMA, seq, type: "unit.heartbeat" };
      return new Response(makeStreamBody([`id: ${seq}\ndata: ${JSON.stringify(event)}\n\n`]));
    };
    const client = new UltraKbClient({ connectionProvider: async () => current, fetchImpl: fakeFetch });
    const stream = new RuntimeEventStream({
      client,
      fetchImpl: fakeFetch,
      baseReconnectMs: 15,
      callbacks: {
        onEvent: (event) => {
          received.push(event.seq);
          if (event.seq === 42) current = restarted;
        },
      },
    });
    stream.start();
    try {
      await vi.waitFor(() => expect(received.slice(0, 2)).toEqual([42, 1]));
      expect(replayHeaders.slice(0, 2)).toEqual([null, null]);
      expect(stream.getLastEventId()).toBe(1);
    } finally {
      stream.stop();
    }
  });

  it("replaces an open stream and ignores task receipts still in flight for the old process", async () => {
    const first = makeConnection();
    const next = { ...first, pid: 1235, port: 9912, baseUrl: "http://127.0.0.1:9912" };
    let resolveOldReceipt!: (response: Response) => void;
    const oldReceipt = new Promise<Response>((resolve) => { resolveOldReceipt = resolve; });
    const oldFetch = vi.fn(() => oldReceipt);
    const reconciled: string[] = [];
    const connected: string[] = [];
    const events: number[] = [];
    let oldSignal: AbortSignal | null | undefined;

    const fakeFetch: typeof fetch = async (input, init) => {
      const url = new URL(String(input));
      if (!url.pathname.endsWith("/events")) {
        if (url.origin === first.baseUrl) return oldFetch();
        return Response.json({
          tasks: [{ id: "fresh-task", kb: "demo", kb_dir: "/tmp/demo", status: "completed" }],
        });
      }
      connected.push(url.origin);
      const old = url.origin === first.baseUrl;
      if (old) oldSignal = init?.signal;
      const event = {
        schema: RUNTIME_EVENT_SCHEMA,
        seq: old ? 81 : 1,
        type: old ? "unit.finished" : "unit.heartbeat",
        task_id: old ? "stale-task" : null,
      };
      return new Response(new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`));
        },
      }));
    };
    const client = new UltraKbClient({ connectionProvider: async () => first, fetchImpl: fakeFetch });
    const stream = new RuntimeEventStream({
      client,
      fetchImpl: fakeFetch,
      callbacks: {
        onEvent: (event) => events.push(event.seq),
        getActiveKb: () => "demo",
        onTaskReconciled: (task) => reconciled.push(task.task_id),
      },
    });
    stream.start();
    try {
      await vi.waitFor(() => expect(oldFetch).toHaveBeenCalledOnce());
      stream.triggerReconnect(next);
      stream.triggerReconnect(next);
      await vi.waitFor(() => expect(reconciled).toEqual(["fresh-task"]));
      resolveOldReceipt(Response.json({ id: "stale-task", kb: "demo" }));
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(oldSignal?.aborted).toBe(true);
      expect(connected).toEqual([first.baseUrl, next.baseUrl]);
      expect(reconciled).toEqual(["fresh-task"]);
      expect(events).toEqual([81, 1]);
    } finally {
      resolveOldReceipt(Response.json({}));
      stream.stop();
    }
  });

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

      const receipt = (taskId: string, sourceId: string) => ({
        task_id: taskId,
        kb: "demo",
        kind: "import",
        status: "partial",
        results: [{ source_id: sourceId, status: "partial" }],
      });
      if (url.includes("/api/v1/runtime/tasks/task-1")) {
        return new Response(
          JSON.stringify(receipt("task-1", "src-1")),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.includes("/api/v1/runtime/tasks?kb=demo")) {
        return Response.json({ tasks: [receipt("task-2", "src-2")], total: 1 });
      }

      const diagnosticsSource = url.match(/\/api\/v1\/runtime\/sources\/(src-\d)\/diagnostics/)?.[1];
      if (diagnosticsSource) {
        return new Response(
          JSON.stringify({
            kb: "demo",
            source_id: diagnosticsSource,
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
        getTrackedSourceIds: () => [],
        getActiveKb: () => "demo",
      },
    });

    stream.start();

    await vi.waitFor(
      () => {
        expect(sseAttempt).toBeGreaterThanOrEqual(2);
        expect(receivedEvents.length).toBeGreaterThanOrEqual(2);
        expect(reconciledSources).toEqual(expect.arrayContaining(["src-1", "src-2"]));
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
    expect(reconciledTasks).toEqual(expect.arrayContaining(["task-1", "task-2"]));
  });
});
