import { create } from "zustand";
import { apiClient, formatFriendlyError, normalizeCitationReferences } from "../api/client";
import type { AnswerStyle, ChatFocusPayload, RuntimeEvent } from "../api/types";
import type { ActiveRunState, ChatMessageItem } from "../components/chat/ChatMessageList";
import type { FriendlyErrorInfo } from "../utils/friendlyErrors";
import { useAppStore } from "./useAppStore";

export type ThreadUnreadStatus = "completed" | "error" | null;

export interface ChatThreadState {
  key: string;
  kb: string;
  sessionId: string | null;
  title: string;
  messages: ChatMessageItem[];
  activeRun: ActiveRunState | null;
  unreadStatus: ThreadUnreadStatus;
  sessionError: FriendlyErrorInfo | null;
  lastPrompt: string;
  loadedFromServer: boolean;
  queuedSubmission: { id: string; assistantId: string } | null;
  updatedAt: number;
}

export interface SendChatMessageParams {
  kb: string;
  prompt: string;
  sessionId?: string | null;
  draftKey?: string | null;
  focus?: ChatFocusPayload;
  answerStyle?: AnswerStyle;
  sidecarOnline?: boolean;
  onSessionsInvalidated?: (kb: string) => void;
}

export function chatThreadKey(kb: string, sessionId: string): string {
  return `${kb}::${sessionId}`;
}

export function isDraftThreadKey(key: string): boolean {
  const sep = key.indexOf("::");
  return sep >= 0 && key.slice(sep + 2).startsWith("draft-");
}

// Keep AbortControllers and load promises outside Zustand state so they are
// never cloned/serialized and survive React component mount/unmount cycles.
const controllersByKey = new Map<string, AbortController>();
const inFlightLoads = new Map<string, { promise?: Promise<void> }>();
let draftSeq = 0;

interface ChatStoreState {
  threadsByKey: Record<string, ChatThreadState>;
  activeDraftKeyByKb: Record<string, string | null>;

  setActiveDraftKey: (kb: string, draftKey: string | null) => void;
  selectDraftThread: (kb: string, draftKey: string) => void;
  markThreadRead: (key: string) => void;
  clearSessionError: (key: string) => void;
  loadSession: (
    kb: string,
    sessionId: string,
    opts?: { sidecarOnline?: boolean; force?: boolean },
  ) => Promise<void>;
  sendMessage: (params: SendChatMessageParams) => Promise<void>;
  settleQueuedSubmission: (event: RuntimeEvent) => void;
  refreshQueuedSessions: () => void;
  stopRun: (key: string) => void;
  removeSession: (kb: string, sessionId: string) => void;
  reset: () => void;
}

function isThreadCurrentlyVisible(
  kb: string,
  sessionId: string | null,
  threadKey: string,
  activeDraftKeyByKb: Record<string, string | null>,
): boolean {
  const app = useAppStore.getState();
  const inChatView = app.activeNav === "chat" || app.activeNav === "overview";
  if (!inChatView || app.activeKb !== kb) return false;
  if (sessionId) return app.activeChatSessionId === sessionId;
  return app.activeChatSessionId === null && activeDraftKeyByKb[kb] === threadKey;
}

function makeEmptyThread(key: string, kb: string, sessionId: string | null): ChatThreadState {
  return {
    key,
    kb,
    sessionId,
    title: "",
    messages: [],
    activeRun: null,
    unreadStatus: null,
    sessionError: null,
    lastPrompt: "",
    loadedFromServer: false,
    queuedSubmission: null,
    updatedAt: Date.now(),
  };
}

export const useChatStore = create<ChatStoreState>((set, get) => {
  const updateThread = (
    key: string,
    updater: (thread: ChatThreadState) => ChatThreadState,
  ): void => {
    set((state) => {
      const existing = state.threadsByKey[key];
      if (!existing) return state;
      const updated = updater(existing);
      if (updated === existing) return state;
      return {
        threadsByKey: {
          ...state.threadsByKey,
          [key]: updated,
        },
      };
    });
  };

  const rekeyThread = (oldKey: string, kb: string, realSessionId: string): string => {
    const realKey = chatThreadKey(kb, realSessionId);
    if (oldKey === realKey) return realKey;
    inFlightLoads.delete(realKey);

    const controller = controllersByKey.get(oldKey);
    if (controller) {
      controllersByKey.set(realKey, controller);
      controllersByKey.delete(oldKey);
    }

    const app = useAppStore.getState();
    const viewingOldDraft =
      app.activeKb === kb &&
      app.activeChatSessionId === null &&
      get().activeDraftKeyByKb[kb] === oldKey;

    set((state) => {
      const oldThread = state.threadsByKey[oldKey];
      if (!oldThread) return state;
      const nextThreads = { ...state.threadsByKey };
      delete nextThreads[oldKey];
      nextThreads[realKey] = {
        ...oldThread,
        key: realKey,
        sessionId: realSessionId,
        loadedFromServer: true,
        updatedAt: Date.now(),
      };
      const nextDrafts =
        state.activeDraftKeyByKb[kb] === oldKey
          ? { ...state.activeDraftKeyByKb, [kb]: null }
          : state.activeDraftKeyByKb;
      return {
        threadsByKey: nextThreads,
        activeDraftKeyByKb: nextDrafts,
      };
    });

    // Only switch activeChatSessionId if the user is STILL watching this exact draft;
    // never hijack the user's view if they switched to another conversation or tab.
    if (viewingOldDraft) {
      useAppStore.getState().setActiveChatSessionId(realSessionId);
    }
    return realKey;
  };

  return {
    threadsByKey: {},
    activeDraftKeyByKb: {},

    setActiveDraftKey: (kb, draftKey) => {
      if (!kb) return;
      set((state) => ({
        activeDraftKeyByKb: { ...state.activeDraftKeyByKb, [kb]: draftKey },
      }));
    },

    selectDraftThread: (kb, draftKey) => {
      if (!kb) return;
      set((state) => {
        const existing = state.threadsByKey[draftKey];
        const nextThreads =
          existing && existing.unreadStatus
            ? {
                ...state.threadsByKey,
                [draftKey]: { ...existing, unreadStatus: null },
              }
            : state.threadsByKey;
        return {
          threadsByKey: nextThreads,
          activeDraftKeyByKb: { ...state.activeDraftKeyByKb, [kb]: draftKey },
        };
      });
      useAppStore.getState().setActiveChatSessionId(null);
      useAppStore.getState().setActiveNav("chat");
    },

    markThreadRead: (key) => {
      updateThread(key, (t) => (t.unreadStatus ? { ...t, unreadStatus: null } : t));
    },

    clearSessionError: (key) => {
      updateThread(key, (t) => (t.sessionError ? { ...t, sessionError: null } : t));
    },

    loadSession: async (kb, sessionId, opts) => {
      if (!kb || !sessionId) return;
      const key = chatThreadKey(kb, sessionId);
      const existing = get().threadsByKey[key];
      // Never overwrite an actively streaming session or re-fetch an already loaded one
      if (existing?.activeRun) return;
      if (existing?.loadedFromServer && !opts?.force) return;

      const inflight = inFlightLoads.get(key);
      if (inflight) return inflight.promise;

      const load: { promise?: Promise<void> } = {};
      inFlightLoads.set(key, load);
      const current = () => inFlightLoads.get(key) === load;
      load.promise = (async () => {
        try {
          const loaded = await apiClient.loadChatSession(kb, sessionId);
          if (!current() || get().threadsByKey[key]?.activeRun) return;
          const queued = get().threadsByKey[key]?.queuedSubmission;
          if (queued && !loaded.submission_ids?.includes(queued.id)) return;

          const perTurnCitations = loaded.assistant_citations ?? loaded.citations ?? [];
          const nextMessages: ChatMessageItem[] = [];
          for (let i = 0; i < loaded.user_turns.length; i++) {
            const userText = loaded.user_turns[i];
            nextMessages.push({ id: `u-${i}`, role: "user", content: userText });
            if (loaded.assistant_texts[i] !== undefined) {
              const turnCitations = normalizeCitationReferences(perTurnCitations[i]);
              nextMessages.push({
                id: `a-${i}`,
                role: "assistant",
                content: loaded.assistant_texts[i],
                traces: loaded.assistant_traces?.[i],
                outcome: loaded.answer_outcomes?.[i] ?? null,
                citations: turnCitations.length > 0 ? turnCitations : undefined,
                promptForRegen: userText,
              });
            }
          }

          set((state) => {
            if (!current() || state.threadsByKey[key]?.activeRun) return state;
            return {
              threadsByKey: {
                ...state.threadsByKey,
                [key]: {
                  key,
                  kb,
                  sessionId,
                  title: loaded.title || sessionId,
                  messages: nextMessages,
                  activeRun: null,
                  unreadStatus: queued && !isThreadCurrentlyVisible(kb, sessionId, key, state.activeDraftKeyByKb)
                    ? "completed"
                    : state.threadsByKey[key]?.unreadStatus ?? null,
                  sessionError: null,
                  lastPrompt: loaded.user_turns[loaded.user_turns.length - 1] ?? "",
                  loadedFromServer: true,
                  queuedSubmission: null,
                  updatedAt: Date.now(),
                },
              },
            };
          });
        } catch (err) {
          const thread = get().threadsByKey[key];
          if (!current() || thread?.activeRun || thread?.queuedSubmission) return;
          const friendly = formatFriendlyError(err, {
            activeKb: kb,
            sidecarOnline: opts?.sidecarOnline,
          });
          set((state) => {
            const prev = state.threadsByKey[key] ?? makeEmptyThread(key, kb, sessionId);
            return {
              threadsByKey: {
                ...state.threadsByKey,
                [key]: {
                  ...prev,
                  sessionError: friendly,
                  updatedAt: Date.now(),
                },
              },
            };
          });
        } finally {
          if (current()) inFlightLoads.delete(key);
        }
      })();

      return load.promise;
    },

    settleQueuedSubmission: (event) => {
      const submissionId = event.payload?.submission_id;
      if (event.type !== "chat.final" || typeof submissionId !== "string") return;
      const thread = Object.values(get().threadsByKey).find(
        (item) => item.queuedSubmission?.id === submissionId && item.sessionId === event.session_id,
      );
      if (!thread || thread.activeRun || !thread.sessionId) return;
      inFlightLoads.delete(thread.key);
      if (event.status === "completed") {
        void get().loadSession(thread.kb, thread.sessionId, { force: true });
        return;
      }
      const message = event.message || "排队的问题未能完成。";
      const visible = isThreadCurrentlyVisible(thread.kb, thread.sessionId, thread.key, get().activeDraftKeyByKb);
      updateThread(thread.key, (t) => ({
        ...t,
        queuedSubmission: null,
        unreadStatus: visible ? null : "error",
        sessionError: formatFriendlyError(new Error(message), { activeKb: thread.kb }),
        messages: t.messages.map((item) => item.id === t.queuedSubmission?.assistantId
          ? { ...item, queuedNotice: null, stopped: event.status === "stopped" }
          : item),
        updatedAt: Date.now(),
      }));
    },

    refreshQueuedSessions: () => {
      for (const thread of Object.values(get().threadsByKey)) {
        if (thread.queuedSubmission && thread.sessionId) {
          void get().loadSession(thread.kb, thread.sessionId, { force: true });
        }
      }
    },

    sendMessage: async ({
      kb,
      prompt: rawPrompt,
      sessionId = null,
      draftKey = null,
      focus,
      answerStyle,
      sidecarOnline,
      onSessionsInvalidated,
    }) => {
      const prompt = rawPrompt.trim();
      if (!kb || !prompt) return;

      const startedAt = Date.now();
      let currentKey: string;
      let currentSessionId: string | null = sessionId;

      if (sessionId) {
        currentKey = chatThreadKey(kb, sessionId);
      } else if (draftKey && get().threadsByKey[draftKey] && !get().threadsByKey[draftKey].activeRun) {
        currentKey = draftKey;
      } else {
        currentKey = `${kb}::draft-${++draftSeq}-${startedAt}`;
      }

      // Guard against duplicate concurrent sends within the SAME conversation thread
      const thread = get().threadsByKey[currentKey];
      if (thread?.activeRun || thread?.queuedSubmission) {
        return;
      }
      const reloadHistory = inFlightLoads.delete(currentKey);

      const userMsg: ChatMessageItem = { id: `u-${startedAt}`, role: "user", content: prompt };
      const assistantId = `a-${startedAt}`;
      const assistantMsg: ChatMessageItem = {
        id: assistantId,
        role: "assistant",
        content: "",
        traces: [],
        promptForRegen: prompt,
      };
      const initialRun: ActiveRunState = {
        assistantId,
        stage: "connecting",
        activeToolName: null,
        startedAt,
        lastActivityAt: startedAt,
      };

      set((state) => {
        const prev = state.threadsByKey[currentKey] ?? makeEmptyThread(currentKey, kb, sessionId);
        return {
          threadsByKey: {
            ...state.threadsByKey,
            [currentKey]: {
              ...prev,
              title: prev.title || prompt.slice(0, 32),
              messages: [...prev.messages, userMsg, assistantMsg],
              activeRun: initialRun,
              unreadStatus: null,
              sessionError: null,
              lastPrompt: prompt,
              updatedAt: startedAt,
            },
          },
          activeDraftKeyByKb: sessionId
            ? state.activeDraftKeyByKb
            : { ...state.activeDraftKeyByKb, [kb]: currentKey },
        };
      });

      const controller = new AbortController();
      controllersByKey.set(currentKey, controller);

      let hadError = false;
      let wasAborted = false;
      let completed = false;
      let queued = false;

      const ensureRekeyed = (serverSessionId?: string) => {
        if (!serverSessionId) return;
        currentSessionId = serverSessionId;
        const targetKey = chatThreadKey(kb, serverSessionId);
        if (currentKey !== targetKey) {
          currentKey = rekeyThread(currentKey, kb, serverSessionId);
        }
      };

      try {
        await apiClient.streamChat(
          {
            kb,
            message: prompt,
            session_id: sessionId,
            ...(focus ? { focus } : {}),
            ...(answerStyle ? { answer_style: answerStyle } : {}),
          },
          {
            signal: controller.signal,
            onStart: (serverSessionId) => {
              ensureRekeyed(serverSessionId);
            },
            onStage: (stage) => {
              updateThread(currentKey, (t) =>
                t.activeRun && t.activeRun.assistantId === assistantId
                  ? {
                      ...t,
                      activeRun: {
                        ...t.activeRun,
                        stage,
                        activeToolName: stage === "answering" ? null : t.activeRun.activeToolName,
                        lastActivityAt: Date.now(),
                      },
                      updatedAt: Date.now(),
                    }
                  : t,
              );
            },
            onDelta: (chunk) => {
              updateThread(currentKey, (t) => ({
                ...t,
                activeRun:
                  t.activeRun && t.activeRun.assistantId === assistantId
                    ? {
                        ...t.activeRun,
                        stage: "answering",
                        activeToolName: null,
                        lastActivityAt: Date.now(),
                      }
                    : t.activeRun,
                messages: t.messages.map((m) =>
                  m.id === assistantId ? { ...m, content: m.content + chunk } : m,
                ),
                updatedAt: Date.now(),
              }));
            },
            onToolCall: (name, args, toolCallId) => {
              updateThread(currentKey, (t) => ({
                ...t,
                activeRun:
                  t.activeRun && t.activeRun.assistantId === assistantId
                    ? {
                        ...t.activeRun,
                        stage: "tool",
                        activeToolName: name,
                        lastActivityAt: Date.now(),
                      }
                    : t.activeRun,
                messages: t.messages.map((m) =>
                  m.id === assistantId
                    ? {
                        ...m,
                        traces: [
                          ...(m.traces ?? []),
                          {
                            kind: "tool",
                            name,
                            arguments: args,
                            tool_call_id: toolCallId ?? null,
                            status: "running",
                          },
                        ],
                      }
                    : m,
                ),
                updatedAt: Date.now(),
              }));
            },
            onToolDone: (name, toolCallId) => {
              updateThread(currentKey, (t) => ({
                ...t,
                activeRun:
                  t.activeRun && t.activeRun.assistantId === assistantId
                    ? { ...t.activeRun, activeToolName: null, lastActivityAt: Date.now() }
                    : t.activeRun,
                messages: t.messages.map((m) => {
                  if (m.id !== assistantId || !m.traces?.length) return m;
                  let matched = false;
                  const nextTraces = m.traces.map((step) => {
                    if (matched) return step;
                    const byId = toolCallId && step.tool_call_id === toolCallId;
                    const byName = !toolCallId && step.name === name && step.status === "running";
                    if (byId || byName) {
                      matched = true;
                      return { ...step, status: "done" as const };
                    }
                    return step;
                  });
                  return { ...m, traces: nextTraces };
                }),
                updatedAt: Date.now(),
              }));
            },
            onQueued: (message, serverSessionId, submissionId) => {
              queued = true;
              ensureRekeyed(serverSessionId);
              updateThread(currentKey, (t) => ({
                ...t,
                loadedFromServer: false,
                queuedSubmission: submissionId ? { id: submissionId, assistantId } : null,
                messages: t.messages.map((m) =>
                  m.id === assistantId
                    ? { ...m, queuedNotice: message, durationMs: Date.now() - startedAt }
                    : m,
                ),
                updatedAt: Date.now(),
              }));
            },
            onFinal: (finalData) => {
              completed = true;
              ensureRekeyed(finalData.session_id);
              const parsedCitations = normalizeCitationReferences(finalData.citations);
              const durationMs = Date.now() - startedAt;
              updateThread(currentKey, (t) => ({
                ...t,
                loadedFromServer: true,
                messages: t.messages.map((m) =>
                  m.id === assistantId
                    ? {
                        ...m,
                        content: m.content || finalData.answer || m.content,
                        outcome: finalData.answer_outcome ?? m.outcome,
                        citations: parsedCitations.length > 0 ? parsedCitations : m.citations,
                        traces: m.traces?.map((tr) =>
                          tr.status === "running" ? { ...tr, status: "done" } : tr,
                        ),
                        durationMs,
                      }
                    : m,
                ),
                updatedAt: Date.now(),
              }));
            },
          },
        );
        onSessionsInvalidated?.(kb);
      } catch (err) {
        const durationMs = Date.now() - startedAt;
        if ((err as Error)?.name === "AbortError") {
          wasAborted = true;
          updateThread(currentKey, (t) => ({
            ...t,
            messages: t.messages.map((m) =>
              m.id === assistantId
                ? {
                    ...m,
                    stopped: true,
                    durationMs,
                    traces: m.traces?.map((tr) =>
                      tr.status === "running" ? { ...tr, status: "done" } : tr,
                    ),
                  }
                : m,
            ),
            updatedAt: Date.now(),
          }));
        } else {
          hadError = true;
          const friendly = formatFriendlyError(err, {
            activeKb: kb,
            sidecarOnline,
          });
          updateThread(currentKey, (t) => ({
            ...t,
            messages: t.messages.map((m) =>
              m.id === assistantId
                ? {
                    ...m,
                    error: friendly,
                    durationMs,
                    traces: m.traces?.map((tr) =>
                      tr.status === "running" ? { ...tr, status: "error" } : tr,
                    ),
                  }
                : m,
            ),
            updatedAt: Date.now(),
          }));
        }
      } finally {
        if (controllersByKey.get(currentKey) === controller) {
          controllersByKey.delete(currentKey);
        }
        const stillVisible = isThreadCurrentlyVisible(
          kb,
          currentSessionId,
          currentKey,
          get().activeDraftKeyByKb,
        );
        const nextUnread: ThreadUnreadStatus = !queued && !wasAborted && !stillVisible
          ? (hadError ? "error" : completed ? "completed" : null)
          : null;
        updateThread(currentKey, (t) =>
          t.activeRun?.assistantId === assistantId
            ? { ...t, activeRun: null, unreadStatus: nextUnread }
            : t,
        );
        if (reloadHistory && completed && currentSessionId && get().threadsByKey[currentKey]) {
          void get().loadSession(kb, currentSessionId, { force: true, sidecarOnline });
        }
        const submission = get().threadsByKey[currentKey]?.queuedSubmission;
        if (submission && currentSessionId) {
          const event = useAppStore.getState().recentEvents.find(
            (item) => item.type === "chat.final" && item.payload?.submission_id === submission.id,
          );
          if (event) get().settleQueuedSubmission(event);
          else void get().loadSession(kb, currentSessionId, { force: true, sidecarOnline });
        }
      }
    },

    stopRun: (key) => {
      const controller = controllersByKey.get(key);
      if (controller) {
        controller.abort();
      }
    },

    removeSession: (kb, sessionId) => {
      const key = chatThreadKey(kb, sessionId);
      inFlightLoads.delete(key);
      const controller = controllersByKey.get(key);
      if (controller) {
        controller.abort();
        controllersByKey.delete(key);
      }
      set((state) => {
        if (!(key in state.threadsByKey)) return state;
        const nextThreads = { ...state.threadsByKey };
        delete nextThreads[key];
        return { threadsByKey: nextThreads };
      });
    },

    reset: () => {
      for (const controller of controllersByKey.values()) {
        controller.abort();
      }
      controllersByKey.clear();
      inFlightLoads.clear();
      set({ threadsByKey: {}, activeDraftKeyByKb: {} });
    },
  };
});

// Clicking "+ 新建对话" opens a clean blank draft for the active KB without
// aborting or discarding any in-flight conversation streams.
// Switching back to a completed background thread clears its sidebar status icon.
useAppStore.subscribe((state, prevState) => {
  const chat = useChatStore.getState();
  if (state.chatNewSessionNonce !== prevState.chatNewSessionNonce && state.activeKb) {
    chat.setActiveDraftKey(state.activeKb, null);
    return;
  }
  const inChatView = state.activeNav === "chat" || state.activeNav === "overview";
  if (inChatView && state.activeKb) {
    const visibleKey = state.activeChatSessionId
      ? chatThreadKey(state.activeKb, state.activeChatSessionId)
      : (chat.activeDraftKeyByKb[state.activeKb] ?? null);
    if (visibleKey && chat.threadsByKey[visibleKey]?.unreadStatus) {
      chat.markThreadRead(visibleKey);
    }
  }
});
