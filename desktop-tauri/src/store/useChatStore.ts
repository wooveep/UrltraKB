import { create } from "zustand";
import { apiClient, formatFriendlyError, normalizeCitationReferences } from "../api/client";
import type { ChatFocusPayload } from "../api/types";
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
  updatedAt: number;
}

export interface SendChatMessageParams {
  kb: string;
  prompt: string;
  sessionId?: string | null;
  draftKey?: string | null;
  focus?: ChatFocusPayload;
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
const inFlightLoads = new Map<string, Promise<void>>();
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
      if (inflight) return inflight;

      const promise = (async () => {
        try {
          const loaded = await apiClient.loadChatSession(kb, sessionId);
          // Re-check in case a stream started on this session while loading
          if (get().threadsByKey[key]?.activeRun) return;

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
            if (state.threadsByKey[key]?.activeRun) return state;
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
                  unreadStatus: state.threadsByKey[key]?.unreadStatus ?? null,
                  sessionError: null,
                  lastPrompt: loaded.user_turns[loaded.user_turns.length - 1] ?? "",
                  loadedFromServer: true,
                  updatedAt: Date.now(),
                },
              },
            };
          });
        } catch (err) {
          if (get().threadsByKey[key]?.activeRun) return;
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
          inFlightLoads.delete(key);
        }
      })();

      inFlightLoads.set(key, promise);
      return promise;
    },

    sendMessage: async ({
      kb,
      prompt: rawPrompt,
      sessionId = null,
      draftKey = null,
      focus,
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
      if (get().threadsByKey[currentKey]?.activeRun) {
        return;
      }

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
            onQueued: (message, serverSessionId) => {
              ensureRekeyed(serverSessionId);
              updateThread(currentKey, (t) => ({
                ...t,
                messages: t.messages.map((m) =>
                  m.id === assistantId
                    ? { ...m, queuedNotice: message, durationMs: Date.now() - startedAt }
                    : m,
                ),
                updatedAt: Date.now(),
              }));
            },
            onFinal: (finalData) => {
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
        const nextUnread: ThreadUnreadStatus =
          !wasAborted && !stillVisible ? (hadError ? "error" : "completed") : null;
        updateThread(currentKey, (t) =>
          t.activeRun?.assistantId === assistantId
            ? { ...t, activeRun: null, unreadStatus: nextUnread }
            : t,
        );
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
