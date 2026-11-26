import { parseSseFrames } from "./events";
import type { AnswerStyle, ChatFocusPayload, ChatResponse, SidecarConnection } from "./types";

export interface StreamChatPayload {
  kb: string;
  message: string;
  session_id?: string | null;
  focus?: ChatFocusPayload | Record<string, unknown> | string | null;
  answer_style?: AnswerStyle | null;
}

export interface StreamChatHandlers {
  onStart?: (sessionId?: string) => void;
  onDelta: (chunk: string) => void;
  onToolCall?: (name: string, args?: string, toolCallId?: string) => void;
  onToolDone?: (name: string, toolCallId?: string) => void;
  onStage?: (stage: string, detail?: string) => void;
  onQueued?: (message: string, sessionId?: string, submissionId?: string) => void;
  onError?: (message: string, code?: string) => void;
  onFinal?: (data: Partial<ChatResponse>) => void;
  signal?: AbortSignal;
}

export type StreamErrorFactory = (status: number, detail: string, code?: string) => Error;

/**
 * Stream chat over SSE via POST /api/v1/chat (`stream: true`).
 * Properly handles `error`, `queued`, `progress`/`activity`, `tool_call`, `tool_done`,
 * `delta`, and `final` frames without silently swallowing backend failures.
 */
export async function runChatSseStream(
  conn: SidecarConnection,
  fetchImpl: typeof fetch,
  createError: StreamErrorFactory,
  payload: StreamChatPayload,
  handlers: StreamChatHandlers,
): Promise<void> {
  const url = `${conn.baseUrl.replace(/\/+$/, "")}/api/v1/chat`;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
  };
  if (conn.token) {
    headers.Authorization = `Bearer ${conn.token}`;
  }

  const res = await fetchImpl(url, {
    method: "POST",
    headers,
    body: JSON.stringify({ ...payload, stream: true }),
    signal: handlers.signal,
  });

  if (!res.ok) {
    let detail = res.statusText || "Request failed";
    let code: string | undefined;
    try {
      const errJson = (await res.json()) as {
        detail?: unknown;
        message?: unknown;
        code?: unknown;
      };
      if (typeof errJson.code === "string") code = errJson.code;
      if (typeof errJson.detail === "string") detail = errJson.detail;
      else if (typeof errJson.message === "string") detail = errJson.message;
      else if (errJson.detail !== undefined) detail = JSON.stringify(errJson.detail);
    } catch {
      const text = await res.text().catch(() => "");
      if (text) detail = text;
    }
    throw createError(res.status, detail, code);
  }

  const contentType = res.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    const json = (await res.json()) as Partial<ChatResponse> & {
      queued?: boolean;
      message?: string;
      submission_id?: string;
    };
    if (json.queued) {
      handlers.onQueued?.(
        json.message || "知识库正在后台编译，该问题已加入队列，完成后将自动应答。",
        json.session_id,
        json.submission_id,
      );
      return;
    }
    if (typeof json.answer === "string" && json.answer) {
      handlers.onDelta(json.answer);
    }
    handlers.onFinal?.(json);
    return;
  }

  if (!res.body) {
    throw createError(0, "流式响应体为空，请检查本地引擎状态。", "empty_stream");
  }

  let streamError: Error | null = null;
  let receivedFinal = false;
  let receivedQueued = false;
  let receivedDelta = false;

  const dispatchFrame = (eventName: string | undefined, raw: string) => {
    if (!raw || raw === "[DONE]") return;
    try {
      const parsed = JSON.parse(raw) as Record<string, unknown>;
      const type = (typeof parsed.type === "string" && parsed.type) || eventName || "";

      if (type === "error" || type === "chat.error") {
        const message =
          (typeof parsed.message === "string" && parsed.message) ||
          (typeof parsed.detail === "string" && parsed.detail) ||
          "对话请求未能完成";
        const code = typeof parsed.code === "string" ? parsed.code : undefined;
        handlers.onError?.(message, code);
        streamError = createError(0, message, code);
        return;
      }

      if (type === "queued") {
        receivedQueued = true;
        const message =
          (typeof parsed.message === "string" && parsed.message) ||
          "知识库正在后台编译，该问题已加入队列，完成后将自动应答。";
        const sessionId = typeof parsed.session_id === "string" ? parsed.session_id : undefined;
        const submissionId = typeof parsed.submission_id === "string" ? parsed.submission_id : undefined;
        handlers.onQueued?.(message, sessionId, submissionId);
        return;
      }

      if (type === "progress" || type === "activity") {
        const stage = typeof parsed.stage === "string" ? parsed.stage : "";
        const detail = typeof parsed.message === "string" ? parsed.message : undefined;
        if (stage) handlers.onStage?.(stage, detail);
        return;
      }

      if (type === "tool_done" || type === "chat.tool_done") {
        handlers.onToolDone?.(
          String(parsed.name ?? "tool"),
          typeof parsed.tool_call_id === "string" ? parsed.tool_call_id : undefined,
        );
        return;
      }

      if (type === "tool" || type === "tool_call" || type === "chat.tool_call") {
        handlers.onToolCall?.(
          String(parsed.name ?? "tool"),
          typeof parsed.arguments === "string"
            ? parsed.arguments
            : parsed.arguments
              ? JSON.stringify(parsed.arguments)
              : undefined,
          typeof parsed.tool_call_id === "string" ? parsed.tool_call_id : undefined,
        );
        return;
      }

      if (
        type === "delta" ||
        type === "chat.delta" ||
        typeof parsed.delta === "string" ||
        (type === "" && typeof parsed.text === "string")
      ) {
        const text =
          (typeof parsed.delta === "string" ? parsed.delta : undefined) ??
          (typeof parsed.text === "string" ? parsed.text : undefined) ??
          (typeof parsed.message === "string" ? parsed.message : undefined) ??
          "";
        if (text) {
          receivedDelta = true;
          handlers.onDelta(text);
        }
        return;
      }

      if (
        type === "final" ||
        type === "chat.final" ||
        typeof parsed.answer === "string" ||
        parsed.citations !== undefined
      ) {
        receivedFinal = true;
        handlers.onFinal?.(parsed as Partial<ChatResponse>);
        return;
      }

      if (type === "start") {
        const sessionId =
          typeof parsed.session_id === "string" && parsed.session_id.trim()
            ? parsed.session_id.trim()
            : undefined;
        handlers.onStart?.(sessionId);
        handlers.onStage?.("preparing");
        return;
      }

      if (typeof parsed.stage === "string") {
        handlers.onStage?.(parsed.stage);
      }
    } catch {
      receivedDelta = true;
      handlers.onDelta(raw);
    }
  };

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const { frames, remainder } = parseSseFrames(buffer);
      buffer = remainder;
      for (const frame of frames) {
        dispatchFrame(frame.event, frame.data);
      }
    }

    // Flush any complete trailing frame when stream closes without a trailing blank line
    const trailing = buffer.trim();
    if (trailing) {
      const { frames } = parseSseFrames(`${buffer}\n\n`);
      for (const frame of frames) {
        dispatchFrame(frame.event, frame.data);
      }
    }
  } finally {
    reader.releaseLock();
  }

  if (streamError) {
    throw streamError;
  }

  if (!receivedFinal && !receivedQueued && !receivedDelta) {
    throw createError(
      0,
      "流式连接已提前结束且未返回内容，请检查知识库状态或模型配置。",
      "empty_stream",
    );
  }
}
