/**
 * Unified SSE client for `GET /api/v1/runtime/events` (`ultrakb.runtime.event.v1`).
 *
 * Features:
 * - Authenticates via `Authorization: Bearer <token>` header (never URL query).
 * - Tracks monotonic `seq` and resumes with `Last-Event-ID` header on reconnect.
 * - Monitors heartbeat liveness (`unit.heartbeat` / incoming events).
 * - Triggers persistent reconciliation (`GET /api/v1/runtime/tasks/{id}` &
 *   `GET /api/v1/runtime/sources/{id}/diagnostics`) on `unit.finished` AND after reconnects
 *   so `auto_repaired` / `soft_warning` / `deferred_pages` are never missed.
 */

import {
  RUNTIME_EVENT_SCHEMA,
  type RuntimeEvent,
  type RuntimeTaskDetail,
  type SidecarConnection,
  type SourceDiagnosticsResponse,
} from "./types";
import type { UltraKbClient } from "./client";

export type StreamConnectionState = "idle" | "connecting" | "connected" | "reconnecting" | "offline";

export interface RuntimeEventStreamCallbacks {
  onEvent: (event: RuntimeEvent) => void;
  onStateChange?: (state: StreamConnectionState) => void;
  onHeartbeat?: (timestampMs: number) => void;
  onTaskReconciled?: (task: RuntimeTaskDetail) => void;
  onSourceDiagnosticsReconciled?: (diag: SourceDiagnosticsResponse) => void;
  getTrackedTaskIds?: () => string[];
  getTrackedSourceIds?: () => string[];
  getActiveKb?: () => string | undefined;
}

export interface RuntimeEventStreamOptions {
  client: UltraKbClient;
  callbacks: RuntimeEventStreamCallbacks;
  fetchImpl?: typeof fetch;
  baseReconnectMs?: number;
  maxReconnectMs?: number;
}

export interface ParsedSseFrame {
  id?: string;
  event?: string;
  data: string;
}

/**
 * Pure parser for complete SSE frames separated by blank lines.
 */
export function parseSseFrames(chunkBuffer: string): {
  frames: ParsedSseFrame[];
  remainder: string;
} {
  const normalized = chunkBuffer.replace(/\r\n/g, "\n");
  const parts = normalized.split("\n\n");
  const remainder = parts.pop() ?? "";
  const frames: ParsedSseFrame[] = [];

  for (const rawFrame of parts) {
    if (!rawFrame.trim()) continue;
    let id: string | undefined;
    let event: string | undefined;
    const dataLines: string[] = [];

    for (const line of rawFrame.split("\n")) {
      if (line.startsWith(":")) continue; // SSE comment / keep-alive ping
      if (line.startsWith("id:")) {
        id = line.slice(3).trim();
      } else if (line.startsWith("event:")) {
        event = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }

    if (dataLines.length > 0) {
      frames.push({ id, event, data: dataLines.join("\n") });
    }
  }

  return { frames, remainder };
}

export class RuntimeEventStream {
  private readonly client: UltraKbClient;
  private readonly callbacks: RuntimeEventStreamCallbacks;
  private readonly fetchImpl: typeof fetch;
  private readonly baseReconnectMs: number;
  private readonly maxReconnectMs: number;

  private lastEventId: number | null = null;
  private state: StreamConnectionState = "idle";
  private abortController: AbortController | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private reconnectAttempts = 0;
  private hasConnectedOnce = false;
  private stopped = true;

  constructor(options: RuntimeEventStreamOptions) {
    this.client = options.client;
    this.callbacks = options.callbacks;
    this.fetchImpl = options.fetchImpl ?? ((...args) => fetch(...args));
    this.baseReconnectMs = options.baseReconnectMs ?? 1000;
    this.maxReconnectMs = options.maxReconnectMs ?? 15000;
  }

  getLastEventId(): number | null {
    return this.lastEventId;
  }

  getState(): StreamConnectionState {
    return this.state;
  }

  start(): void {
    if (!this.stopped) return;
    this.stopped = false;
    void this.connect();
  }

  stop(): void {
    this.stopped = true;
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.abortController?.abort();
    this.abortController = null;
    this.setState("idle");
  }

  /**
   * Immediately wake and reconnect the SSE stream (e.g. when `sidecar://ready` fires).
   */
  triggerReconnect(): void {
    if (this.stopped) return;
    if (this.state === "connected") return;
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.reconnectAttempts = 0;
    void this.connect();
  }

  private setState(next: StreamConnectionState): void {
    if (this.state !== next) {
      this.state = next;
      this.callbacks.onStateChange?.(next);
    }
  }

  private async connect(): Promise<void> {
    if (this.stopped) return;
    this.setState(this.hasConnectedOnce ? "reconnecting" : "connecting");

    let conn: SidecarConnection;
    try {
      conn = await this.client.ensureConnection();
    } catch {
      this.scheduleReconnect();
      return;
    }

    if (!conn.online || conn.port === 0) {
      this.setState(conn.version === "initializing" ? "connecting" : "offline");
      this.scheduleReconnect(conn.version === "initializing" ? 150 : undefined);
      return;
    }

    const controller = new AbortController();
    this.abortController = controller;

    const url = `${conn.baseUrl.replace(/\/+$/, "")}/api/v1/runtime/events`;
    const headers: Record<string, string> = {
      Accept: "text/event-stream",
      "Cache-Control": "no-cache",
    };
    if (conn.token) {
      headers.Authorization = `Bearer ${conn.token}`;
    }
    if (this.lastEventId !== null) {
      headers["Last-Event-ID"] = String(this.lastEventId);
    }

    try {
      const response = await this.fetchImpl(url, {
        method: "GET",
        headers,
        signal: controller.signal,
      });

      if (!response.ok || !response.body) {
        this.scheduleReconnect();
        return;
      }

      const wasReconnect = this.hasConnectedOnce;
      this.hasConnectedOnce = true;
      this.reconnectAttempts = 0;
      this.setState("connected");
      this.callbacks.onHeartbeat?.(Date.now());

      // Reconcile persisted state after every reconnect so missed events are recovered.
      if (wasReconnect) {
        void this.reconcileTrackedEntities();
      }

      await this.readStream(response.body);
      if (!this.stopped) {
        this.scheduleReconnect();
      }
    } catch {
      if (!this.stopped) {
        this.scheduleReconnect();
      }
    }
  }

  private async readStream(body: ReadableStream<Uint8Array>): Promise<void> {
    const reader = body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    try {
      while (!this.stopped) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const { frames, remainder } = parseSseFrames(buffer);
        buffer = remainder;
        for (const frame of frames) {
          this.handleFrame(frame);
        }
      }
    } finally {
      reader.releaseLock();
    }
  }

  private handleFrame(frame: ParsedSseFrame): void {
    let parsed: unknown;
    try {
      parsed = JSON.parse(frame.data);
    } catch {
      return;
    }

    if (
      typeof parsed !== "object" ||
      parsed === null ||
      (parsed as Record<string, unknown>).schema !== RUNTIME_EVENT_SCHEMA
    ) {
      return;
    }

    const event = parsed as RuntimeEvent;
    const frameSeq = frame.id ? Number(frame.id) : event.seq;
    if (Number.isFinite(frameSeq) && frameSeq > 0) {
      if (this.lastEventId === null || frameSeq > this.lastEventId) {
        this.lastEventId = frameSeq;
      }
    }

    this.callbacks.onHeartbeat?.(Date.now());
    this.callbacks.onEvent(event);

    // Mandatory Stage 0 reconciliation rule: on `unit.finished`, fetch persistent task + source diagnostics.
    if (event.type === "unit.finished") {
      void this.reconcileFinishedUnit(event.task_id ?? undefined, event.source_id ?? undefined, event.kb_id ?? undefined);
    }
  }

  async reconcileFinishedUnit(taskId?: string, sourceId?: string, kbId?: string): Promise<void> {
    const kb = kbId ?? this.callbacks.getActiveKb?.();
    const ops: Array<Promise<void>> = [];

    if (taskId) {
      ops.push(
        this.client
          .getRuntimeTask(taskId)
          .then((task) => {
            this.callbacks.onTaskReconciled?.(task);
          })
          .catch(() => {
            // Best-effort reconciliation; UI keeps live event state until next sync.
          }),
      );
    }

    if (sourceId && kb) {
      ops.push(
        this.client
          .getSourceDiagnostics(sourceId, kb)
          .then((diag) => {
            this.callbacks.onSourceDiagnosticsReconciled?.(diag);
          })
          .catch(() => {
            // Best-effort reconciliation.
          }),
      );
    }

    await Promise.all(ops);
  }

  async reconcileTrackedEntities(): Promise<void> {
    const kb = this.callbacks.getActiveKb?.();
    const taskIds = this.callbacks.getTrackedTaskIds?.() ?? [];
    const sourceIds = this.callbacks.getTrackedSourceIds?.() ?? [];

    await Promise.all([
      ...taskIds.map((id) =>
        this.client
          .getRuntimeTask(id)
          .then((task) => this.callbacks.onTaskReconciled?.(task))
          .catch(() => undefined),
      ),
      ...(kb
        ? sourceIds.map((id) =>
            this.client
              .getSourceDiagnostics(id, kb)
              .then((diag) => this.callbacks.onSourceDiagnosticsReconciled?.(diag))
              .catch(() => undefined),
          )
        : []),
    ]);
  }

  private scheduleReconnect(overrideDelayMs?: number): void {
    if (this.stopped) return;
    if (overrideDelayMs === undefined) {
      this.setState("reconnecting");
    }
    const delay =
      overrideDelayMs ??
      Math.min(this.baseReconnectMs * Math.pow(2, this.reconnectAttempts), this.maxReconnectMs);
    if (overrideDelayMs === undefined) {
      this.reconnectAttempts += 1;
    }
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      void this.connect();
    }, delay);
  }
}
