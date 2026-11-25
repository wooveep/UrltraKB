import React, { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  BookOpen,
  Check,
  ChevronDown,
  Copy,
  FileSearch,
  FileText,
  RefreshCw,
  Sparkles,
  UploadCloud,
  Wrench,
} from "lucide-react";
import { apiClient, formatFriendlyError, normalizeCitationReferences } from "../api/client";
import { providersApi } from "../api/providersApi";
import { isTauriRuntime, pickDirectory } from "../api/tauriBridge";
import type {
  ChatFocusPayload,
  ChatTraceStep,
  CitationReference,
  DocumentItem,
  ValidationMode,
} from "../api/types";
import { ChatComposer } from "../components/ChatComposer";
import { ColdStartGuideCard } from "../components/ColdStartGuideCard";
import { MarkdownRenderer } from "../components/MarkdownRenderer";
import { SourceVerificationDrawer } from "../components/SourceVerificationDrawer";
import { Badge, Button } from "../components/ui";
import { useAppStore } from "../store/useAppStore";
import type { FriendlyErrorInfo } from "../utils/friendlyErrors";
import { inferKbNameFromPath } from "../utils/kbName";
import { OUTCOME_LABELS, SUGGESTION_CARDS } from "./chatConstants";

interface ChatMessageItem {
  id: string;
  role: "user" | "assistant";
  content: string;
  traces?: ChatTraceStep[];
  outcome?: string | null;
  citations?: CitationReference[];
}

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
    pushToast,
  } = useAppStore();

  const queryClient = useQueryClient();
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [sessionTitle, setSessionTitle] = useState<string>("");
  const [input, setInput] = useState(chatDraftPrompt);
  const [streaming, setStreaming] = useState(false);
  const [errorInfo, setErrorInfo] = useState<FriendlyErrorInfo | null>(null);
  const [lastPrompt, setLastPrompt] = useState<string>("");
  const [recovering, setRecovering] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);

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

  const messageRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const scrollEndRef = useRef<HTMLDivElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const lastLoadedSessionRef = useRef<string | null>(null);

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
    setMessages([]);
    setSessionTitle("");
    setErrorInfo(null);
    setDrawerOpen(false);
    setAnchorCitations(undefined);
    lastLoadedSessionRef.current = null;
  }, [activeKb, chatNewSessionNonce]);

  // Load session when selected from left sidebar
  useEffect(() => {
    if (!activeKb || !activeChatSessionId) return;
    if (lastLoadedSessionRef.current === activeChatSessionId) return;

    let cancelled = false;
    lastLoadedSessionRef.current = activeChatSessionId;
    setErrorInfo(null);

    void apiClient
      .loadChatSession(activeKb, activeChatSessionId)
      .then((loaded) => {
        if (cancelled) return;
        setSessionTitle(loaded.title || activeChatSessionId);
        const perTurnCitations = loaded.assistant_citations ?? loaded.citations ?? [];
        const next: ChatMessageItem[] = [];
        for (let i = 0; i < loaded.user_turns.length; i++) {
          next.push({ id: `u-${i}`, role: "user", content: loaded.user_turns[i] });
          if (loaded.assistant_texts[i] !== undefined) {
            const turnCitations = normalizeCitationReferences(perTurnCitations[i]);
            next.push({
              id: `a-${i}`,
              role: "assistant",
              content: loaded.assistant_texts[i],
              traces: loaded.assistant_traces?.[i],
              outcome: loaded.answer_outcomes?.[i] ?? null,
              citations: turnCitations.length > 0 ? turnCitations : undefined,
            });
          }
        }
        setMessages(next);
      })
      .catch((err) => {
        if (!cancelled) {
          setErrorInfo(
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
      setErrorInfo(formatFriendlyError(null, { activeKb: "" }));
      return;
    }

    const structuredFocus = buildStructuredFocus();
    setLastPrompt(prompt);
    setInput("");
    setErrorInfo(null);
    const userMsg: ChatMessageItem = { id: `u-${Date.now()}`, role: "user", content: prompt };
    const assistantId = `a-${Date.now()}`;
    const assistantMsg: ChatMessageItem = {
      id: assistantId,
      role: "assistant",
      content: "",
      traces: [],
    };
    setMessages((prev) => [...prev, userMsg, assistantMsg]);
    if (!sessionTitle) setSessionTitle(prompt.slice(0, 32));
    setStreaming(true);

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
          onDelta: (chunk) => {
            setMessages((prev) =>
              prev.map((m) => (m.id === assistantId ? { ...m, content: m.content + chunk } : m)),
            );
          },
          onToolCall: (name, args) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? {
                      ...m,
                      traces: [...(m.traces ?? []), { kind: "tool", name, arguments: args }],
                    }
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
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? {
                      ...m,
                      content: m.content || finalData.answer || m.content,
                      outcome: finalData.answer_outcome ?? m.outcome,
                      citations: parsedCitations.length > 0 ? parsedCitations : m.citations,
                    }
                  : m,
              ),
            );
          },
        },
      );
      await queryClient.invalidateQueries({ queryKey: ["chat-sessions", activeKb] });
    } catch (err) {
      if ((err as Error)?.name !== "AbortError") {
        setErrorInfo(
          formatFriendlyError(err, {
            activeKb,
            sidecarOnline: connection?.online,
          }),
        );
      }
    } finally {
      abortRef.current = null;
      setStreaming(false);
    }
  };

  const handleRecoveryAction = async (action?: FriendlyErrorInfo["action"]) => {
    if (!action) return;
    if (action === "open_settings") {
      setActiveNav("settings");
    } else if (action === "create_kb") {
      await handleColdStartSelectKb();
    } else if (action === "restart_sidecar") {
      setRecovering(true);
      try {
        const next = await apiClient.restartSidecar();
        setConnection(next);
        if (next.online) {
          setErrorInfo(null);
          pushToast({ title: `Sidecar 已恢复在线 (:${next.port})`, tone: "success" });
        }
      } finally {
        setRecovering(false);
      }
    } else if (action === "retry" && lastPrompt) {
      setErrorInfo(null);
      await sendPrompt(lastPrompt);
    }
  };

  const handleStopStream = () => {
    abortRef.current?.abort();
    setStreaming(false);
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

  return (
    <div className="flex h-full min-h-0 w-full overflow-hidden">
      {/* Main Conversational Canvas */}
      <div className="relative flex min-w-0 flex-1 flex-col overflow-hidden">
        {/* Minimal Airy Header Bar */}
        <header className="flex h-14 shrink-0 items-center justify-between gap-3 px-6">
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

        {/* Empty Welcome Hero State vs Active Conversation Stream */}
        {isHeroEmpty ? (
          <div className="ukb-hero-backdrop flex flex-1 flex-col items-center justify-center overflow-y-auto px-6 pb-12">
            <div className="w-full max-w-[780px] space-y-7">
              {/* Luminous Frosted Emblem + Clean Balanced Welcome Headline */}
              <div className="flex flex-col items-center text-center">
                <div className="ukb-hero-orb flex h-14 w-14 items-center justify-center rounded-[18px]">
                  <Sparkles className="h-6 w-6 stroke-[1.75]" aria-hidden="true" />
                </div>
                <h1 className="mt-5 text-[1.625rem] font-semibold tracking-[-0.015em] text-[var(--text-primary)] sm:text-[1.75rem] [text-wrap:balance]">
                  问点什么，或直接拖入文档构建知识库
                </h1>
                <p className="mt-2.5 max-w-xl text-sm font-normal leading-relaxed text-[var(--text-secondary)] [text-wrap:pretty]">
                  基于 PageIndex 树索引与互联 Wiki 进行无向量精准推理，每一条结论均可一键核验原文出处。
                </p>

                {/* Quick Context Capsules */}
                {activeKb && (
                  <div className="mt-5 flex flex-wrap items-center justify-center gap-2.5">
                    <button
                      type="button"
                      onClick={() => openLibrarySpace("import")}
                      className="ukb-btn ukb-btn-secondary ukb-interactive inline-flex min-h-9 cursor-pointer items-center gap-1.5 rounded-full px-4 py-1.5 text-sm font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                    >
                      <FileText className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
                      <span className="tabular-nums">已索引 {documents.length} 篇资料</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => openLibrarySpace("wiki")}
                      className="ukb-btn ukb-btn-secondary ukb-interactive inline-flex min-h-9 cursor-pointer items-center gap-1.5 rounded-full px-4 py-1.5 text-sm font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                    >
                      <BookOpen className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
                      <span className="tabular-nums">{conceptCount} 个 Wiki 页面</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setQuickImportOpen(true)}
                      className="ukb-btn ukb-btn-subtle ukb-interactive inline-flex min-h-9 cursor-pointer items-center gap-1.5 rounded-full px-4 py-1.5 text-sm font-medium"
                    >
                      <UploadCloud className="h-4 w-4" aria-hidden="true" />
                      <span>零拷贝导入资料</span>
                    </button>
                  </div>
                )}
              </div>

              {/* Zero-Config Cold-Start 2-Step Onboarding Card */}
              {showColdStartGuide && (
                <ColdStartGuideCard
                  hasActiveKb={Boolean(activeKb)}
                  activeKb={activeKb}
                  hasModelKey={hasApiKey}
                  onSelectOrCreateKb={() => void handleColdStartSelectKb()}
                  onConfigureModel={() => setActiveNav("settings")}
                />
              )}

              {/* Hero Frosted Floating Composer Island */}
              <ChatComposer
                hero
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

              {/* 3 Clickable Smart Suggestion Cards */}
              {!showColdStartGuide && (
                <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-3">
                  {SUGGESTION_CARDS.map((card) => {
                    const Icon = card.icon;
                    return (
                      <button
                        key={card.title}
                        type="button"
                        disabled={!activeKb}
                        onClick={() => void sendPrompt(card.prompt)}
                        className="ukb-card-interactive ukb-surface-transition group flex cursor-pointer flex-col items-start rounded-2xl p-4.5 text-left disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        <span className="ukb-interactive flex h-9 w-9 items-center justify-center rounded-xl bg-[var(--bg-elevated)] text-[var(--accent-text-soft)] group-hover:bg-[var(--accent-soft)] group-hover:text-[var(--accent)]">
                          <Icon className="h-4 w-4" aria-hidden="true" />
                        </span>
                        <div className="mt-3 text-[0.9375rem] font-semibold tracking-[-0.01em] text-[var(--text-primary)]">
                          {card.title}
                        </div>
                        <p className="mt-1.5 text-[0.8125rem] font-normal leading-normal text-[var(--text-muted)]">
                          {card.subtitle}
                        </p>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        ) : (
          <>
            {/* Active Conversation Reading Column */}
            <div className="flex-1 overflow-y-auto px-6 pb-8 pt-2">
              <div className="mx-auto max-w-[820px] space-y-8">
                {messages.map((msg) => {
                  const toolTraces = (msg.traces ?? []).filter((t) => t.kind === "tool");
                  const outcomeMeta = msg.outcome ? OUTCOME_LABELS[msg.outcome] : null;
                  const citationCount = msg.citations?.length ?? 0;
                  return (
                    <div
                      key={msg.id}
                      ref={(el) => {
                        messageRefs.current[msg.id] = el;
                      }}
                      className={`flex flex-col ${msg.role === "user" ? "items-end" : "items-start"}`}
                    >
                      {msg.role === "user" ? (
                        <div className="max-w-[80%] rounded-[18px] rounded-tr-sm bg-[var(--accent-soft)] px-4.5 py-3 text-[0.96875rem] font-normal leading-relaxed text-[var(--text-primary)]">
                          <div className="whitespace-pre-wrap">{msg.content}</div>
                        </div>
                      ) : (
                        <article className="w-full rounded-[20px] bg-[var(--bg-frosted)] p-5 shadow-[var(--shadow-card)] backdrop-blur-md sm:p-6">
                          {/* Assistant Header + Collapsible Thinking/Retrieval Timeline */}
                          <div className="mb-3.5 flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2.5">
                              <span className="ukb-brand-mark flex h-7 w-7 items-center justify-center rounded-lg text-xs font-semibold">
                                U
                              </span>
                              <span className="text-sm font-semibold text-[var(--text-primary)]">
                                UltraKB 助手
                              </span>
                              {outcomeMeta && (
                                <Badge tone={outcomeMeta.tone} dot>
                                  {outcomeMeta.label}
                                </Badge>
                              )}
                            </div>

                            {msg.content && (
                              <div className="flex items-center gap-1.5">
                                <button
                                  type="button"
                                  onClick={() => openVerificationDrawer(msg)}
                                  className="ukb-btn ukb-btn-subtle ukb-interactive inline-flex cursor-pointer items-center gap-1.5 rounded-full px-3 py-1 text-[0.8125rem] font-medium"
                                >
                                  <FileSearch className="h-3.5 w-3.5" aria-hidden="true" />
                                  <span>
                                    {citationCount > 0
                                      ? `核对出处 (${citationCount})`
                                      : "核对出处"}
                                  </span>
                                </button>
                                <button
                                  type="button"
                                  onClick={() => handleCopyMessage(msg)}
                                  aria-label="复制回答内容"
                                  className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-full text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                                >
                                  {copiedId === msg.id ? (
                                    <Check
                                      className="h-4 w-4 text-[var(--status-repaired)]"
                                      aria-hidden="true"
                                    />
                                  ) : (
                                    <Copy className="h-4 w-4" aria-hidden="true" />
                                  )}
                                </button>
                              </div>
                            )}
                          </div>

                          {toolTraces.length > 0 && (
                            <details className="mb-4 rounded-2xl bg-[var(--bg-elevated)]/70 text-[0.8125rem]">
                              <summary className="flex cursor-pointer list-none items-center gap-2 px-3.5 py-2.5 font-medium text-[var(--text-secondary)]">
                                <Wrench
                                  className="h-4 w-4 text-[var(--accent)]"
                                  aria-hidden="true"
                                />
                                <span className="tabular-nums">
                                  思考与检索轨迹 · 已执行 {toolTraces.length} 步工具检索
                                </span>
                                <ChevronDown
                                  className="ml-auto h-4 w-4 text-[var(--text-muted)]"
                                  aria-hidden="true"
                                />
                              </summary>
                              <ol className="space-y-2 border-t border-[var(--border-divider)] px-4 py-3 font-mono text-[0.8125rem] text-[var(--text-muted)]">
                                {toolTraces.map((t, i) => (
                                  <li key={i} className="relative flex items-start gap-2.5">
                                    <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[var(--accent-soft)] text-xs font-medium text-[var(--accent-text-soft)] tabular-nums">
                                      {i + 1}
                                    </span>
                                    <span className="break-all leading-relaxed">
                                      <strong className="font-semibold text-[var(--text-primary)]">
                                        {t.name}
                                      </strong>
                                      ({t.arguments || ""})
                                    </span>
                                  </li>
                                ))}
                              </ol>
                            </details>
                          )}

                          <MarkdownRenderer
                            content={
                              msg.content || (streaming ? "正在检索知识库并推理组织回答..." : "")
                            }
                            kb={activeKb}
                            apiBaseUrl={connection?.baseUrl}
                            enableCitations
                            onWikilinkClick={(target) => navigateToWikiPage(target)}
                            onCitationClick={(num) => openVerificationDrawer(msg, num)}
                          />
                        </article>
                      )}
                    </div>
                  );
                })}
                <div ref={scrollEndRef} />
              </div>
            </div>

            {errorInfo && (
              <div
                role="alert"
                data-testid="chat-error-banner"
                className="ukb-semantic-card ukb-semantic-error mx-auto mb-2 flex w-full max-w-[820px] flex-wrap items-center justify-between gap-3 rounded-xl px-4 py-3 text-sm"
              >
                <div className="flex min-w-0 items-start gap-2.5">
                  <AlertCircle
                    className="mt-0.5 h-4 w-4 shrink-0 text-[var(--status-error)]"
                    aria-hidden="true"
                  />
                  <div className="min-w-0">
                    <div className="font-semibold text-[var(--status-error)]">
                      {errorInfo.title}
                    </div>
                    <p className="mt-0.5 text-[0.8125rem] leading-normal text-[var(--text-secondary)]">
                      {errorInfo.description}
                    </p>
                  </div>
                </div>
                {errorInfo.action && errorInfo.actionLabel && (
                  <Button
                    variant="secondary"
                    size="xs"
                    loading={recovering}
                    icon={
                      errorInfo.action === "retry" || errorInfo.action === "restart_sidecar" ? (
                        <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : undefined
                    }
                    onClick={() => void handleRecoveryAction(errorInfo.action)}
                  >
                    {errorInfo.actionLabel}
                  </Button>
                )}
              </div>
            )}

            {/* Floating Bottom Composer Island */}
            <div className="shrink-0 px-6 pb-5 pt-2">
              <div className="mx-auto max-w-[820px]">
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
