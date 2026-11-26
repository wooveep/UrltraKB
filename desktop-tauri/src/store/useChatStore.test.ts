import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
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
      toasts: [],
    });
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
