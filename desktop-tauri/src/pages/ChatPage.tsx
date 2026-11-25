import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, FileSearch } from "lucide-react";
import { apiClient, formatFriendlyError, normalizeCitationReferences } from "../api/client";
import { providersApi } from "../api/providersApi";
import { isTauriRuntime, pickDirectory } from "../api/tauriBridge";
import type {
  ChatFocusPayload,
  CitationReference,
  DocumentItem,
  ValidationMode,
} from "../api/types";
import { ChatComposer } from "../components/ChatComposer";
import { ChatHeroView } from "../components/chat/ChatHeroView";
import {
  ChatMessageList,
  type ActiveRunState,
  type ChatMessageItem,
} from "../components/chat/ChatMessageList";
import { SourceVerificationDrawer } from "../components/SourceVerificationDrawer";
import { Badge, Button } from "../components/ui";
import { useAppStore } from "../store/useAppStore";
import type { FriendlyErrorInfo, RecoveryActionKind } from "../utils/friendlyErrors";
import { inferKbNameFromPath } from "../utils/kbName";

export const ChatPage: React.FC = () => {
  const {
    activeKb,
    connection,
    setConnection,
    activeChatSessionId,
    setActiveChatSessionId,
    chatNewSessionNonce,
    chatFocusContext,
    focusContextInChat,
    chatDraftPrompt,
    setChatDraftPrompt,
    preferredValidationMode,
    setPreferredValidationMode,
    setActiveNav,
    navigateToWikiPage,
    openLibrarySpace,
    openNewKbModal,
    setQuickImportOpen,
    setKbRepairOpen,
    pushToast,
  } = useAppStore();

  const queryClient = useQueryClient();
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [sessionTitle, setSessionTitle] = useState<string>("");
  const [input, setInput] = useState(chatDraftPrompt);
  const [activeRun, setActiveRun] = useState<ActiveRunState | null>(null);
  const [sessionError, setSessionError] = useState<FriendlyErrorInfo | null>(null);
  const [lastPrompt, setLastPrompt] = useState<string>("");
  const [recovering, setRecovering] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [showScrollBottom, setShowScrollBottom] = useState(false);

  // Right-side Source & Citation Verification Drawer
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [selectedDoc, setSelectedDoc] = useState<DocumentItem | null>(null);
  const [sourcePage, setSourcePage] = useState(1);
  const [anchorMessageId, setAnchorMessageId] = useState<string | null>(null);
  const [anchorMessageContent, setAnchorMessageContent] = useState("");
  const [anchorCitations, setAnchorCitations] = useState<CitationReference[] | undefined>(
    undefined,
  );
  const [selectedCitationIndex, setSelectedCitationIndex] = useState<number | null>(null);

  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const pinnedToBottomRef = useRef(true);
  const messageRefs = useRef<Record<string, HTMLElement | null>>({});
  const abortRef = useRef<AbortController | null>(null);
  const lastLoadedSessionRef = useRef<string | null>(null);

  const streaming = activeRun !== null;

  const docsQuery = useQuery({
    queryKey: ["kb-docs", activeKb],
    queryFn: () => apiClient.listDocuments(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const globalConfigQuery = useQuery({
    queryKey: ["global-config"],
    queryFn: () => apiClient.getGlobalConfig(),
    retry: false,
  });

  const kbConfigQuery = useQuery({
    queryKey: ["kb-config", activeKb],
    queryFn: () => apiClient.getKbConfig(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const providersQuery = useQuery({
    queryKey: ["model-providers", activeKb || "global"],
    queryFn: () => providersApi.listProviders(activeKb || undefined),
    retry: false,
  });

  const handleQuickSelectModel = async (providerId: string, modelId: string) => {
    try {
      await providersApi.activateProvider(providerId, modelId);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["model-providers"] }),
        queryClient.invalidateQueries({ queryKey: ["global-config"] }),
        queryClient.invalidateQueries({ queryKey: ["kb-config"] }),
      ]);
      pushToast({ title: `已切换模型：${modelId}`, tone: "success" });
    } catch (err) {
      pushToast({
        title: "切换模型失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    }
  };

  const documents = docsQuery.data?.documents ?? [];
  const conceptCount =
    (docsQuery.data?.concepts.length ?? 0) +
    (docsQuery.data?.entities.length ?? 0) +
    (docsQuery.data?.summaries.length ?? 0);

  const effectiveModel = kbConfigQuery.data?.model || globalConfigQuery.data?.model || "";
  const isOllamaModel = effectiveModel.trim().toLowerCase().startsWith("ollama/");
  const configResolved = globalConfigQuery.isSuccess || kbConfigQuery.isSuccess;
  const hasApiKey = Boolean(
    kbConfigQuery.data?.has_api_key || globalConfigQuery.data?.has_api_key || isOllamaModel,
  );
  const showColdStartGuide = !activeKb || (configResolved && !hasApiKey);

  // Sync draft prompt injected from external focus triggers
  useEffect(() => {
    if (chatDraftPrompt) {
      setInput(chatDraftPrompt);
      setChatDraftPrompt("");
    }
  }, [chatDraftPrompt, setChatDraftPrompt]);

  // Reset messages when user clicks "+ 新建对话" or switches KB
  useEffect(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setActiveRun(null);
    setMessages([]);
    setSessionTitle("");
    setSessionError(null);
    setDrawerOpen(false);
    setAnchorCitations(undefined);
    setShowScrollBottom(false);
    pinnedToBottomRef.current = true;
    lastLoadedSessionRef.current = null;
  }, [activeKb, chatNewSessionNonce]);

  // Load session when selected from left sidebar
  useEffect(() => {
    if (!activeKb || !activeChatSessionId) return;
    if (lastLoadedSessionRef.current === activeChatSessionId) return;

    let cancelled = false;
    lastLoadedSessionRef.current = activeChatSessionId;
    setSessionError(null);

    void apiClient
      .loadChatSession(activeKb, activeChatSessionId)
      .then((loaded) => {
        if (cancelled) return;
        setSessionTitle(loaded.title || activeChatSessionId);
        const perTurnCitations = loaded.assistant_citations ?? loaded.citations ?? [];
        const next: ChatMessageItem[] = [];
        for (let i = 0; i < loaded.user_turns.length; i++) {
          const userText = loaded.user_turns[i];
          next.push({ id: `u-${i}`, role: "user", content: userText });
          if (loaded.assistant_texts[i] !== undefined) {
            const turnCitations = normalizeCitationReferences(perTurnCitations[i]);
            next.push({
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
        setMessages(next);
      })
      .catch((err) => {
        if (!cancelled) {
          setSessionError(
            formatFriendlyError(err, {
              activeKb,
              sidecarOnline: connection?.online,
            }),
          );
        }
      });

    return () => {
      cancelled = true;
    };
  }, [activeKb, activeChatSessionId, connection?.online]);

  // Auto-follow conversation tail while user stays pinned near bottom
  const handleScrollerScroll = useCallback(() => {
    const el = scrollerRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const nearBottom = distanceFromBottom <= 80;
    pinnedToBottomRef.current = nearBottom;
    setShowScrollBottom(!nearBottom && el.scrollHeight > el.clientHeight + 120);
  }, []);

  const scrollToBottom = useCallback((smooth = true) => {
    const el = scrollerRef.current;
    if (!el) return;
    pinnedToBottomRef.current = true;
    setShowScrollBottom(false);
    if (typeof el.scrollTo === "function") {
      el.scrollTo({ top: el.scrollHeight, behavior: smooth ? "smooth" : "auto" });
    } else {
      el.scrollTop = el.scrollHeight;
    }
  }, []);

  useEffect(() => {
    if (messages.length > 0 && pinnedToBottomRef.current) {
      scrollToBottom(false);
    }
  }, [messages, activeRun?.stage, scrollToBottom]);

  const handleToggleValidationMode = async (mode: ValidationMode) => {
    setPreferredValidationMode(mode);
    try {
      await apiClient.updateValidationSettings({
        kb: activeKb || undefined,
        mode,
        allow_partial_publish: mode === "lenient",
      });
      pushToast({
        title: mode === "lenient" ? "已切换为智能容错模式" : "已切换为严格审计模式",
        tone: "info",
      });
    } catch {
      // Keep local preference even if sidecar is temporarily unreachable
    }
  };

  const handleColdStartSelectKb = async () => {
    if (isTauriRuntime()) {
      try {
        const dir = await pickDirectory("选择本地文件夹创建或打开知识库");
        if (dir) {
          openNewKbModal({ name: inferKbNameFromPath(dir), path: dir });
          return;
        }
      } catch (err) {
        pushToast({
          title: "无法调起系统文件夹选择器",
          description:
            err instanceof Error
              ? `${err.message}；您可直接在弹窗中输入本地目录路径。`
              : "您可直接在弹窗中输入本地目录路径。",
          tone: "warning",
        });
      }
    }
    openNewKbModal();
  };

  const openVerificationDrawer = (msg?: ChatMessageItem, citationNum?: number) => {
    if (msg) {
      setAnchorMessageId(msg.id);
      setAnchorMessageContent(msg.content);
      setAnchorCitations(msg.citations);
    }
    setSelectedCitationIndex(citationNum ?? null);
    setDrawerOpen(true);
    if (!selectedDoc && documents.length > 0) {
      setSelectedDoc(documents[0]);
    }
    if (citationNum && citationNum >= 1) {
      setSourcePage(citationNum);
    }
  };

  const scrollBackToAnswer = () => {
    if (!anchorMessageId) return;
    messageRefs.current[anchorMessageId]?.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  const buildStructuredFocus = (): ChatFocusPayload | undefined => {
    if (!chatFocusContext) return undefined;
    const matchedDoc =
      chatFocusContext.kind === "document"
        ? documents.find(
            (d) => d.source_id === chatFocusContext.id || d.hash === chatFocusContext.id,
          )
        : undefined;
    return {
      kind: chatFocusContext.kind,
      id: chatFocusContext.id,
      label: chatFocusContext.label,
      ...(chatFocusContext.kind === "document"
        ? {
            source_id: matchedDoc ? (matchedDoc.source_id ?? null) : chatFocusContext.id,
            hash: matchedDoc?.hash ?? null,
          }
        : {
            path: chatFocusContext.id,
          }),
    };
  };

  const sendPrompt = async (rawText: string) => {
    const prompt = rawText.trim();
    if (!prompt || streaming) return;
    if (!activeKb) {
      setSessionError(formatFriendlyError(null, { activeKb: "" }));
      return;
    }

    const structuredFocus = buildStructuredFocus();
    const startedAt = Date.now();
    setLastPrompt(prompt);
    setInput("");
    setSessionError(null);
    pinnedToBottomRef.current = true;

    const userMsg: ChatMessageItem = { id: `u-${startedAt}`, role: "user", content: prompt };
    const assistantId = `a-${startedAt}`;
    const assistantMsg: ChatMessageItem = {
      id: assistantId,
      role: "assistant",
      content: "",
      traces: [],
      promptForRegen: prompt,
    };
    setMessages((prev) => [...prev, userMsg, assistantMsg]);
    if (!sessionTitle) setSessionTitle(prompt.slice(0, 32));
    setActiveRun({
      assistantId,
      stage: "connecting",
      activeToolName: null,
      startedAt,
      lastActivityAt: startedAt,
    });

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await apiClient.streamChat(
        {
          kb: activeKb,
          message: prompt,
          session_id: activeChatSessionId,
          ...(structuredFocus ? { focus: structuredFocus } : {}),
        },
        {
          signal: controller.signal,
          onStage: (stage) => {
            setActiveRun((prev) =>
              prev && prev.assistantId === assistantId
                ? {
                    ...prev,
                    stage,
                    activeToolName: stage === "answering" ? null : prev.activeToolName,
                    lastActivityAt: Date.now(),
                  }
                : prev,
            );
          },
          onDelta: (chunk) => {
            setActiveRun((prev) =>
              prev && prev.assistantId === assistantId
                ? { ...prev, stage: "answering", activeToolName: null, lastActivityAt: Date.now() }
                : prev,
            );
            setMessages((prev) =>
              prev.map((m) => (m.id === assistantId ? { ...m, content: m.content + chunk } : m)),
            );
          },
          onToolCall: (name, args, toolCallId) => {
            setActiveRun((prev) =>
              prev && prev.assistantId === assistantId
                ? { ...prev, stage: "tool", activeToolName: name, lastActivityAt: Date.now() }
                : prev,
            );
            setMessages((prev) =>
              prev.map((m) =>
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
            );
          },
          onToolDone: (name, toolCallId) => {
            setActiveRun((prev) =>
              prev && prev.assistantId === assistantId
                ? { ...prev, activeToolName: null, lastActivityAt: Date.now() }
                : prev,
            );
            setMessages((prev) =>
              prev.map((m) => {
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
            );
          },
          onQueued: (message, sessionId) => {
            if (sessionId) {
              lastLoadedSessionRef.current = sessionId;
              setActiveChatSessionId(sessionId);
            }
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? { ...m, queuedNotice: message, durationMs: Date.now() - startedAt }
                  : m,
              ),
            );
          },
          onFinal: (finalData) => {
            if (finalData.session_id) {
              lastLoadedSessionRef.current = finalData.session_id;
              setActiveChatSessionId(finalData.session_id);
            }
            const parsedCitations = normalizeCitationReferences(finalData.citations);
            const durationMs = Date.now() - startedAt;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? {
                      ...m,
                      content: m.content || finalData.answer || m.content,
                      outcome: finalData.answer_outcome ?? m.outcome,
                      citations: parsedCitations.length > 0 ? parsedCitations : m.citations,
                      traces: m.traces?.map((t) =>
                        t.status === "running" ? { ...t, status: "done" } : t,
                      ),
                      durationMs,
                    }
                  : m,
              ),
            );
          },
        },
      );
      await queryClient.invalidateQueries({ queryKey: ["chat-sessions", activeKb] });
    } catch (err) {
      const durationMs = Date.now() - startedAt;
      if ((err as Error)?.name === "AbortError") {
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantId
              ? {
                  ...m,
                  stopped: true,
                  durationMs,
                  traces: m.traces?.map((t) =>
                    t.status === "running" ? { ...t, status: "done" } : t,
                  ),
                }
              : m,
          ),
        );
      } else {
        const friendly = formatFriendlyError(err, {
          activeKb,
          sidecarOnline: connection?.online,
        });
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantId
              ? {
                  ...m,
                  error: friendly,
                  durationMs,
                  traces: m.traces?.map((t) =>
                    t.status === "running" ? { ...t, status: "error" } : t,
                  ),
                }
              : m,
          ),
        );
      }
    } finally {
      abortRef.current = null;
      setActiveRun(null);
    }
  };

  const handleRecoveryAction = async (action: RecoveryActionKind, retryPrompt?: string) => {
    if (action === "open_settings") {
      setActiveNav("settings");
    } else if (action === "create_kb") {
      await handleColdStartSelectKb();
    } else if (action === "repair_kb") {
      setKbRepairOpen(true);
    } else if (action === "restart_sidecar") {
      setRecovering(true);
      try {
        const next = await apiClient.restartSidecar();
        setConnection(next);
        if (next.online) {
          setSessionError(null);
          pushToast({ title: `Sidecar 已恢复在线 (:${next.port})`, tone: "success" });
        }
      } finally {
        setRecovering(false);
      }
    } else if (action === "retry") {
      const targetPrompt = retryPrompt || lastPrompt;
      if (targetPrompt) {
        setSessionError(null);
        await sendPrompt(targetPrompt);
      }
    }
  };

  const handleStopStream = () => {
    abortRef.current?.abort();
  };

  const handleCopyMessage = (msg: ChatMessageItem) => {
    if (!navigator.clipboard?.writeText) return;
    void navigator.clipboard.writeText(msg.content).then(() => {
      setCopiedId(msg.id);
      window.setTimeout(() => setCopiedId((prev) => (prev === msg.id ? null : prev)), 1500);
    });
  };

  const isHeroEmpty = messages.length === 0;
  const headerTitle = useMemo(
    () => sessionTitle || (activeKb ? `${activeKb} · 智能问答` : "UltraKB AI 对话"),
    [sessionTitle, activeKb],
  );

  const lastAssistantId = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].role === "assistant") return messages[i].id;
    }
    return null;
  }, [messages]);

  return (
    <div className="flex h-full min-h-0 w-full overflow-hidden">
      {/* Main Conversational Canvas */}
      <div className="relative flex min-w-0 flex-1 flex-col overflow-hidden">
        {/* Minimal Airy Header Bar */}
        <header className="flex h-13 shrink-0 items-center justify-between gap-3 px-6">
          <div className="flex min-w-0 items-center gap-2.5">
            {!isHeroEmpty && (
              <h1 className="truncate text-[0.9375rem] font-semibold tracking-[-0.01em] text-[var(--text-primary)]">
                {headerTitle}
              </h1>
            )}
            {activeKb && (
              <Badge tone="neutral" dot>
                {activeKb}
              </Badge>
            )}
          </div>

          <div className="flex items-center gap-2">
            <Button
              variant={drawerOpen ? "subtle" : "secondary"}
              size="sm"
              icon={<FileSearch className="h-4 w-4" aria-hidden="true" />}
              onClick={() => {
                if (drawerOpen) setDrawerOpen(false);
                else openVerificationDrawer();
              }}
            >
              原文核对
            </Button>
          </div>
        </header>

        {/* Empty Welcome Hero State vs DeepSeek-Harness-Inspired Editorial Stream */}
        {isHeroEmpty ? (
          <ChatHeroView
            activeKb={activeKb}
            documents={documents}
            conceptCount={conceptCount}
            showColdStartGuide={showColdStartGuide}
            hasApiKey={hasApiKey}
            sessionError={sessionError}
            recovering={recovering}
            input={input}
            streaming={streaming}
            chatFocusContext={chatFocusContext}
            validationMode={preferredValidationMode}
            providers={providersQuery.data?.providers ?? []}
            activeProviderId={providersQuery.data?.active_provider}
            activeModelId={providersQuery.data?.active_model}
            effectiveModel={effectiveModel}
            onChangeInput={setInput}
            onSubmitPrompt={(p) => void sendPrompt(p)}
            onStop={handleStopStream}
            onChangeFocusContext={(ctx) => focusContextInChat(ctx)}
            onToggleValidationMode={(m) => void handleToggleValidationMode(m)}
            onOpenQuickImport={() => setQuickImportOpen(true)}
            onSelectModel={(pid, mid) => void handleQuickSelectModel(pid, mid)}
            onOpenModelSettings={() => setActiveNav("settings")}
            onOpenLibrarySpace={(tab) => openLibrarySpace(tab)}
            onColdStartSelectKb={() => void handleColdStartSelectKb()}
            onRecoveryAction={(act) => void handleRecoveryAction(act)}
          />
        ) : (
          <>
            <ChatMessageList
              messages={messages}
              activeRun={activeRun}
              lastAssistantId={lastAssistantId}
              activeKb={activeKb}
              apiBaseUrl={connection?.baseUrl}
              copiedId={copiedId}
              recovering={recovering}
              sessionError={sessionError}
              scrollerRef={scrollerRef}
              messageRefs={messageRefs}
              onScroll={handleScrollerScroll}
              onCopy={handleCopyMessage}
              onRegenerate={(prompt) => void sendPrompt(prompt)}
              onVerifyCitations={(msg, num) => openVerificationDrawer(msg, num)}
              onWikilinkClick={(target) => navigateToWikiPage(target)}
              onOpenSettings={() => setActiveNav("settings")}
              onRecoveryAction={(act, prompt) => void handleRecoveryAction(act, prompt)}
            />

            {/* Floating Bottom Composer Island + Scroll-to-Bottom Pill */}
            <div className="relative shrink-0 px-6 pb-5 pt-2">
              {showScrollBottom && (
                <div className="pointer-events-none absolute -top-11 left-0 right-0 flex justify-center">
                  <button
                    type="button"
                    onClick={() => scrollToBottom(true)}
                    aria-label="滚动到底部"
                    className="ukb-frosted ukb-interactive pointer-events-auto inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-full px-3 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  >
                    <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>回到底部</span>
                  </button>
                </div>
              )}

              <div className="mx-auto max-w-[760px]">
                <ChatComposer
                  value={input}
                  onChange={setInput}
                  onSubmit={() => void sendPrompt(input)}
                  onStop={handleStopStream}
                  streaming={streaming}
                  disabled={!activeKb}
                  activeKb={activeKb}
                  documents={documents}
                  focusContext={chatFocusContext}
                  onChangeFocusContext={(ctx) => focusContextInChat(ctx)}
                  validationMode={preferredValidationMode}
                  onToggleValidationMode={(m) => void handleToggleValidationMode(m)}
                  onOpenQuickImport={() => setQuickImportOpen(true)}
                  providers={providersQuery.data?.providers ?? []}
                  activeProviderId={providersQuery.data?.active_provider}
                  activeModelId={providersQuery.data?.active_model}
                  effectiveModel={effectiveModel}
                  onSelectModel={(pid, mid) => void handleQuickSelectModel(pid, mid)}
                  onOpenModelSettings={() => setActiveNav("settings")}
                />
              </div>
            </div>
          </>
        )}
      </div>

      {/* Right-Side Slide-In Source & Citation Verification Drawer */}
      {drawerOpen && (
        <div className="flex shrink-0 p-3 pl-0">
          <SourceVerificationDrawer
            activeKb={activeKb}
            apiBaseUrl={connection?.baseUrl}
            documents={documents}
            selectedDoc={selectedDoc}
            onSelectDoc={setSelectedDoc}
            sourcePage={sourcePage}
            onSourcePageChange={setSourcePage}
            anchorMessageId={anchorMessageId}
            anchorMessageContent={anchorMessageContent}
            anchorCitations={anchorCitations}
            selectedCitationIndex={selectedCitationIndex}
            onScrollBackToAnswer={scrollBackToAnswer}
            onClose={() => setDrawerOpen(false)}
          />
        </div>
      )}
    </div>
  );
};
