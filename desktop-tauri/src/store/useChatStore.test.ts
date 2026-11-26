import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import { RUNTIME_EVENT_SCHEMA, type RuntimeEvent } from "../api/types";
import { useAppStore } from "./useAppStore";
import { chatThreadKey, useChatStore } from "./useChatStore";

describe("useChatStore parallel background streaming", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useChatStore.getState().reset();
    useAppStore.setState({
      activeKb: "kb-alpha",
      activeNav: "chat",
      activeChatSessionId: null,
      recentEvents: [],
      toasts: [],
    });
  });

  it("keeps a completed turn when an older history response arrives later", async () => {
    let deliver!: () => void;
    const sessionId = "sess-history-race";
    const kb = "kb-alpha";
    const old = { session_id: sessionId, title: "Session", turn_count: 1,
      user_turns: ["old question"], assistant_texts: ["old answer"], version: "v1" };
    vi.spyOn(apiClient, "loadChatSession").mockImplementationOnce(() =>
      new Promise((resolve) => { deliver = () => resolve(old); }),
    ).mockResolvedValue({ ...old, turn_count: 2,
      user_turns: ["old question", "new question"], assistant_texts: ["old answer", "new answer"], version: "v2" });
    const loading = useChatStore.getState().loadSession(kb, sessionId);
    vi.spyOn(apiClient, "streamChat").mockImplementationOnce(async (_payload, handlers) => {
      handlers.onStart?.(sessionId);
      handlers.onFinal?.({ session_id: sessionId, answer: "new answer", turn_count: 2 });
    });
    await useChatStore.getState().sendMessage({kb, sessionId, prompt: "new question"});
    deliver();
    await loading;
    const contents = useChatStore.getState().threadsByKey[chatThreadKey(kb, sessionId)].messages.map((m) => m.content);
    expect(contents).toContain("new answer");
  });

  it("ignores a history response for a removed session", async () => {
    let deliver!: () => void;
    const kb = "kb-alpha";
    const sessionId = "sess-removed";
    vi.spyOn(apiClient, "loadChatSession").mockImplementationOnce(() => new Promise((resolve) => {
      deliver = () => resolve({ session_id: sessionId, title: "Removed", turn_count: 0,
        user_turns: [], assistant_texts: [], version: "v1" });
    }));
    const loading = useChatStore.getState().loadSession(kb, sessionId);
    useChatStore.getState().removeSession(kb, sessionId);
    deliver();
    await loading;
    expect(useChatStore.getState().threadsByKey[chatThreadKey(kb, sessionId)]).toBeUndefined();
  });

  it.each([false, true])("loads the queued answer by submission ID with early event %s", async (early) => {
    const kb = "kb-alpha";
    const sessionId = "queued-session";
    const submissionId = "queued-submission";
    const event: RuntimeEvent = {
      schema: RUNTIME_EVENT_SCHEMA,
      seq: 1,
      ts: new Date().toISOString(),
      type: "chat.final",
      session_id: sessionId,
      status: "completed",
      payload: { submission_id: submissionId },
    };
    const deliver = (update: RuntimeEvent) => {
      useAppStore.getState().applyRuntimeEvent(update);
      useChatStore.getState().settleQueuedSubmission(update);
    };
    const loaded = {
      session_id: sessionId,
      title: "Queued",
      turn_count: 1,
      user_turns: ["next question"],
      assistant_texts: ["Saved response"],
      submission_ids: [submissionId],
      version: "v1",
    };
    const load = vi.spyOn(apiClient, "loadChatSession").mockResolvedValue(loaded);
    if (!early) load.mockResolvedValueOnce({ ...loaded, submission_ids: ["older-submission"] });
    vi.spyOn(apiClient, "streamChat").mockImplementationOnce(async (_payload, handlers) => {
      if (early) deliver(event);
      handlers.onQueued?.("Waiting for the KB", sessionId, submissionId);
    });
    useAppStore.getState().setActiveNav("import");
    await useChatStore.getState().sendMessage({ kb, prompt: "next question" });
    const key = chatThreadKey(kb, sessionId);
    const thread = () => useChatStore.getState().threadsByKey[key];
    if (!early) {
      expect(thread()?.queuedSubmission?.id).toBe(submissionId);
      expect(thread()?.loadedFromServer).toBe(false);
      expect(thread()?.unreadStatus).toBeNull();
      expect(thread()?.messages[1].queuedNotice).toBe("Waiting for the KB");
      deliver({ ...event, payload: { submission_id: "unrelated-submission" } });
      expect(load).toHaveBeenCalledTimes(1);
      deliver(event);
    }
    await vi.waitFor(() => expect(thread()?.messages[1].content).toBe("Saved response"));
    expect(thread()?.queuedSubmission).toBeNull();
    expect(thread()?.unreadStatus).toBe("completed");
    expect(thread()?.messages[1].queuedNotice).toBeUndefined();
  });

  it("re-keys a new draft silently when user already navigated away before onStart arrives", async () => {
    let fireStart!: () => void;
    let fireFinish!: () => void;

    vi.spyOn(apiClient, "streamChat").mockImplementationOnce(async (_payload, handlers) => {
      await new Promise<void>((resolve) => {
        fireStart = resolve;
      });
      handlers.onStart?.("sess-late-1");
      handlers.onDelta("后台延迟返回的内容");
      await new Promise<void>((resolve) => {
        fireFinish = resolve;
      });
      handlers.onFinal?.({
        session_id: "sess-late-1",
        answer: "后台延迟返回的内容",
        turn_count: 1,
      });
    });

    const runPromise = useChatStore.getState().sendMessage({
      kb: "kb-alpha",
      prompt: "后台新对话测试",
    });

    // User immediately clicks "+ 新建对话" and navigates to Library before onStart fires
    useAppStore.getState().startNewChat();
    useAppStore.getState().setActiveNav("import");

    fireStart();
    await Promise.resolve();

    // View must NOT be hijacked back to sess-late-1
    expect(useAppStore.getState().activeNav).toBe("import");
    expect(useAppStore.getState().activeChatSessionId).toBeNull();

    // Thread is cleanly re-keyed under real session ID
    const realKey = chatThreadKey("kb-alpha", "sess-late-1");
    expect(useChatStore.getState().threadsByKey[realKey]?.sessionId).toBe("sess-late-1");

    fireFinish();
    await runPromise;

    expect(useChatStore.getState().threadsByKey[realKey]?.messages[1]?.content).toBe(
      "后台延迟返回的内容",
    );
    expect(useChatStore.getState().threadsByKey[realKey]?.activeRun).toBeNull();
    // Background completion updates sidebar thread status icon instead of popping a toast
    expect(useChatStore.getState().threadsByKey[realKey]?.unreadStatus).toBe("completed");
    expect(useAppStore.getState().toasts).toHaveLength(0);

    // Switching back to that conversation clears its unread status icon
    useAppStore.getState().setActiveChatSessionId("sess-late-1");
    useAppStore.getState().setActiveNav("chat");
    expect(useChatStore.getState().threadsByKey[realKey]?.unreadStatus).toBeNull();
  });

  it("stopRun aborts only the targeted session while other parallel sessions keep streaming", async () => {
    let finishB!: () => void;
    let abortedA = false;
    let abortedB = false;

    vi.spyOn(apiClient, "streamChat")
      .mockImplementationOnce(async (_payload, handlers) => {
        handlers.onStart?.("sess-a");
        await new Promise<void>((_resolve, reject) => {
          handlers.signal?.addEventListener("abort", () => {
            abortedA = true;
            const err = new Error("Aborted");
            err.name = "AbortError";
            reject(err);
          });
        });
      })
      .mockImplementationOnce(async (_payload, handlers) => {
        handlers.onStart?.("sess-b");
        handlers.signal?.addEventListener("abort", () => {
          abortedB = true;
        });
        await new Promise<void>((resolve) => {
          finishB = resolve;
        });
        handlers.onDelta("B 正常完成");
        handlers.onFinal?.({ session_id: "sess-b", answer: "B 正常完成", turn_count: 1 });
      });

    const pA = useChatStore
      .getState()
      .sendMessage({ kb: "kb-alpha", sessionId: "sess-a", prompt: "问题 A" });
    const pB = useChatStore
      .getState()
      .sendMessage({ kb: "kb-alpha", sessionId: "sess-b", prompt: "问题 B" });

    useChatStore.getState().stopRun(chatThreadKey("kb-alpha", "sess-a"));
    await pA;

    expect(abortedA).toBe(true);
    expect(abortedB).toBe(false);
    expect(useChatStore.getState().threadsByKey[chatThreadKey("kb-alpha", "sess-a")]?.messages[1]?.stopped).toBe(
      true,
    );

    finishB();
    await pB;
    expect(useChatStore.getState().threadsByKey[chatThreadKey("kb-alpha", "sess-b")]?.messages[1]?.content).toBe(
      "B 正常完成",
    );
  });

  it("loadSession does not overwrite an actively streaming session", async () => {
    let finishStream!: () => void;
    const loadSpy = vi.spyOn(apiClient, "loadChatSession").mockResolvedValue({
      session_id: "sess-live",
      title: "旧历史",
      turn_count: 1,
      user_turns: ["旧问题"],
      assistant_texts: ["旧回答"],
      version: "v1",
    });

    vi.spyOn(apiClient, "streamChat").mockImplementationOnce(async (_payload, handlers) => {
      handlers.onStart?.("sess-live");
      handlers.onDelta("实时流式内容");
      await new Promise<void>((resolve) => {
        finishStream = resolve;
      });
      handlers.onFinal?.({ session_id: "sess-live", answer: "实时流式内容", turn_count: 2 });
    });

    const streamPromise = useChatStore
      .getState()
      .sendMessage({ kb: "kb-alpha", sessionId: "sess-live", prompt: "实时问题" });

    await useChatStore.getState().loadSession("kb-alpha", "sess-live");
    expect(loadSpy).not.toHaveBeenCalled();

    finishStream();
    await streamPromise;

    const thread = useChatStore.getState().threadsByKey[chatThreadKey("kb-alpha", "sess-live")];
    expect(thread?.messages[1]?.content).toBe("实时流式内容");
  });
});
