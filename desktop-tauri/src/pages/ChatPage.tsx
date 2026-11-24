import React, { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  Check,
  ChevronDown,
  Compass,
  Copy,
  FileSearch,
  FileText,
  Layers,
  Sparkles,
  UploadCloud,
  Wrench,
} from "lucide-react";
import { apiClient } from "../api/client";
import type { ChatTraceStep, DocumentItem, ValidationMode } from "../api/types";
import { ChatComposer } from "../components/ChatComposer";
import { MarkdownRenderer } from "../components/MarkdownRenderer";
import { SourceVerificationDrawer } from "../components/SourceVerificationDrawer";
import { Badge, Button } from "../components/ui";
import { useAppStore } from "../store/useAppStore";

interface ChatMessageItem {
  id: string;
  role: "user" | "assistant";
  content: string;
  traces?: ChatTraceStep[];
  outcome?: string | null;
}

const OUTCOME_LABELS: Record<string, { label: string; tone: "repaired" | "warning" | "error" }> = {
  answered: { label: "证据充分", tone: "repaired" },
  partial: { label: "部分命中", tone: "warning" },
  insufficient_evidence: { label: "证据不足", tone: "warning" },
  evidence_rejected: { label: "证据冲突", tone: "error" },
};

const SUGGESTION_CARDS = [
  {
    icon: Compass,
    title: "梳理核心概念脉络",
    subtitle: "总结当前知识库里最关键的架构与术语关系",
    prompt: "请基于当前知识库梳理核心概念之间的关系，并列出最值得精读的原始章节与出处。",
  },
  {
    icon: Layers,
    title: "对比多篇文档观点",
    subtitle: "定位不同来源在关键结论上的异同与依据",
    prompt: "请对比知识库中不同资料在同一核心问题上的观点差异，并逐条标注引用来源。",
  },
  {
    icon: FileSearch,
    title: "提炼可落地的行动清单",
    subtitle: "从已索引资料中提取关键步骤、公式与最佳实践",
    prompt: "请从知识库提炼一份可直接执行的最佳实践与关键指标清单，并给出对应文档依据。",
  },
] as const;

export const ChatPage: React.FC = () => {
  const {
    activeKb,
    connection,
    activeChatSessionId,
    setActiveChatSessionId,
    chatNewSessionNonce,
    chatFocusContext,
    focusContextInChat,
    chatDraftPrompt,
    setChatDraftPrompt,
    preferredValidationMode,
    setPreferredValidationMode,
    navigateToWikiPage,
    openLibrarySpace,
    setQuickImportOpen,
    pushToast,
  } = useAppStore();

  const queryClient = useQueryClient();
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [sessionTitle, setSessionTitle] = useState<string>("");
  const [input, setInput] = useState(chatDraftPrompt);
  const [streaming, setStreaming] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  // Right-side Source & Citation Verification Drawer
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [selectedDoc, setSelectedDoc] = useState<DocumentItem | null>(null);
  const [sourcePage, setSourcePage] = useState(1);
  const [anchorMessageId, setAnchorMessageId] = useState<string | null>(null);
  const [anchorMessageContent, setAnchorMessageContent] = useState("");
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

  const documents = docsQuery.data?.documents ?? [];
  const conceptCount =
    (docsQuery.data?.concepts.length ?? 0) +
    (docsQuery.data?.entities.length ?? 0) +
    (docsQuery.data?.summaries.length ?? 0);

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
    setErrorMsg(null);
    setDrawerOpen(false);
    lastLoadedSessionRef.current = null;
  }, [activeKb, chatNewSessionNonce]);

  // Load session when selected from left sidebar
  useEffect(() => {
    if (!activeKb || !activeChatSessionId) return;
    if (lastLoadedSessionRef.current === activeChatSessionId) return;

    let cancelled = false;
    lastLoadedSessionRef.current = activeChatSessionId;
    setErrorMsg(null);

    void apiClient
      .loadChatSession(activeKb, activeChatSessionId)
      .then((loaded) => {
        if (cancelled) return;
        setSessionTitle(loaded.title || activeChatSessionId);
        const next: ChatMessageItem[] = [];
        for (let i = 0; i < loaded.user_turns.length; i++) {
          next.push({ id: `u-${i}`, role: "user", content: loaded.user_turns[i] });
          if (loaded.assistant_texts[i] !== undefined) {
            next.push({
              id: `a-${i}`,
              role: "assistant",
              content: loaded.assistant_texts[i],
              traces: loaded.assistant_traces?.[i],
              outcome: loaded.answer_outcomes?.[i] ?? null,
            });
          }
        }
        setMessages(next);
      })
      .catch((err) => {
        if (!cancelled) {
          setErrorMsg(err instanceof Error ? err.message : "加载历史对话失败");
        }
      });

    return () => {
      cancelled = true;
    };
  }, [activeKb, activeChatSessionId]);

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

  const openVerificationDrawer = (msg?: ChatMessageItem, citationNum?: number) => {
    if (msg) {
      setAnchorMessageId(msg.id);
      setAnchorMessageContent(msg.content);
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

  const sendPrompt = async (rawText: string) => {
    const prompt = rawText.trim();
    if (!prompt || !activeKb || streaming) return;

    const effectiveMessage = chatFocusContext
      ? `[聚焦上下文：${chatFocusContext.label}] ${prompt}`
      : prompt;

    setInput("");
    setErrorMsg(null);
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
        { kb: activeKb, message: effectiveMessage, session_id: activeChatSessionId },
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
            if (finalData.answer_outcome) {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantId ? { ...m, outcome: finalData.answer_outcome } : m,
                ),
              );
            }
          },
        },
      );
      await queryClient.invalidateQueries({ queryKey: ["chat-sessions", activeKb] });
    } catch (err) {
      if ((err as Error)?.name !== "AbortError") {
        setErrorMsg(err instanceof Error ? err.message : "发送消息失败");
      }
    } finally {
      abortRef.current = null;
      setStreaming(false);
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
        <header className="flex h-13 shrink-0 items-center justify-between gap-3 px-6">
          <div className="flex min-w-0 items-center gap-2.5">
            {!isHeroEmpty && (
              <h1 className="truncate text-sm font-semibold tracking-tight text-[var(--text-primary)]">
                {headerTitle}
              </h1>
            )}
            {activeKb && (
              <Badge tone="accent" dot>
                {activeKb}
              </Badge>
            )}
          </div>

          <div className="flex items-center gap-2">
            <Button
              variant={drawerOpen ? "subtle" : "secondary"}
              size="xs"
              icon={<FileSearch className="h-3.5 w-3.5" aria-hidden="true" />}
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
          <div className="ukb-hero-backdrop flex flex-1 flex-col items-center justify-center overflow-y-auto px-6 pb-10">
            <div className="w-full max-w-[780px] space-y-6">
              {/* Brand Orb + Clean Welcome Headline */}
              <div className="flex flex-col items-center text-center">
                <div className="ukb-hero-orb flex h-14 w-14 items-center justify-center rounded-[18px] text-white">
                  <Sparkles className="h-7 w-7" aria-hidden="true" />
                </div>
                <h1 className="mt-5 text-2xl font-bold tracking-tight text-[var(--text-primary)] sm:text-[28px]">
                  问点什么，或直接拖入文档构建知识库
                </h1>
                <p className="mt-2 max-w-xl text-xs leading-relaxed text-[var(--text-secondary)]">
                  基于 PageIndex 树索引与互联 Wiki 进行无向量精准推理，每一条结论均可一键核验原文出处。
                </p>

                {/* Quick Context Capsules */}
                <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
                  <button
                    type="button"
                    onClick={() => openLibrarySpace("import")}
                    className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-1.5 text-xs font-medium text-[var(--text-secondary)] shadow-2xs transition-all hover:border-[var(--accent-border)] hover:text-[var(--accent-text-soft)]"
                  >
                    <FileText className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                    <span className="tabular-nums">已索引 {documents.length} 篇资料</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => openLibrarySpace("wiki")}
                    className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-1.5 text-xs font-medium text-[var(--text-secondary)] shadow-2xs transition-all hover:border-[var(--accent-border)] hover:text-[var(--accent-text-soft)]"
                  >
                    <BookOpen className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                    <span className="tabular-nums">{conceptCount} 个 Wiki 页面</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setQuickImportOpen(true)}
                    className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3.5 py-1.5 text-xs font-medium text-[var(--accent-text-soft)] transition-all hover:brightness-97"
                  >
                    <UploadCloud className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>零拷贝导入资料</span>
                  </button>
                </div>
              </div>

              {/* Hero Pure-White Floating Composer Island */}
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
              />

              {/* 3 Clickable Smart Suggestion Cards */}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                {SUGGESTION_CARDS.map((card) => {
                  const Icon = card.icon;
                  return (
                    <button
                      key={card.title}
                      type="button"
                      disabled={!activeKb}
                      onClick={() => void sendPrompt(card.prompt)}
                      className="ukb-card group flex cursor-pointer flex-col items-start rounded-2xl p-4 text-left transition-all duration-150 hover:-translate-y-0.5 hover:border-[var(--accent-border)] disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent-text-soft)] transition-colors group-hover:bg-[var(--accent)] group-hover:text-white">
                        <Icon className="h-4 w-4" aria-hidden="true" />
                      </span>
                      <div className="mt-3 text-xs font-semibold text-[var(--text-primary)]">
                        {card.title}
                      </div>
                      <p className="mt-1 text-[11px] leading-relaxed text-[var(--text-muted)]">
                        {card.subtitle}
                      </p>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        ) : (
          <>
            {/* Active Conversation Reading Column */}
            <div className="flex-1 overflow-y-auto px-6 pb-8 pt-2">
              <div className="mx-auto max-w-[820px] space-y-7">
                {messages.map((msg) => {
                  const toolTraces = (msg.traces ?? []).filter((t) => t.kind === "tool");
                  const outcomeMeta = msg.outcome ? OUTCOME_LABELS[msg.outcome] : null;
                  return (
                    <div
                      key={msg.id}
                      ref={(el) => {
                        messageRefs.current[msg.id] = el;
                      }}
                      className={`flex flex-col ${msg.role === "user" ? "items-end" : "items-start"}`}
                    >
                      {msg.role === "user" ? (
                        <div className="max-w-[80%] rounded-[18px] rounded-tr-sm border border-[var(--accent-border)]/70 bg-[var(--accent-soft)] px-4.5 py-3 text-[14px] leading-relaxed text-[var(--text-primary)] shadow-2xs">
                          <div className="whitespace-pre-wrap">{msg.content}</div>
                        </div>
                      ) : (
                        <article className="ukb-card w-full rounded-[20px] p-5 sm:p-6">
                          {/* Assistant Header + Collapsible Thinking/Retrieval Timeline */}
                          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                              <span className="ukb-brand-btn flex h-6 w-6 items-center justify-center rounded-lg text-[10px] font-bold text-white">
                                U
                              </span>
                              <span className="text-xs font-semibold text-[var(--text-primary)]">
                                UltraKB 助手
                              </span>
                              {outcomeMeta && (
                                <Badge tone={outcomeMeta.tone} dot>
                                  {outcomeMeta.label}
                                </Badge>
                              )}
                            </div>

                            {msg.content && (
                              <div className="flex items-center gap-1">
                                <button
                                  type="button"
                                  onClick={() => openVerificationDrawer(msg)}
                                  className="inline-flex cursor-pointer items-center gap-1 rounded-full bg-[var(--accent-soft)] px-2.5 py-1 text-[11px] font-medium text-[var(--accent-text-soft)] transition-colors hover:brightness-97"
                                >
                                  <FileSearch className="h-3 w-3" aria-hidden="true" />
                                  <span>核对出处</span>
                                </button>
                                <button
                                  type="button"
                                  onClick={() => handleCopyMessage(msg)}
                                  aria-label="复制回答内容"
                                  className="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-full text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                                >
                                  {copiedId === msg.id ? (
                                    <Check
                                      className="h-3.5 w-3.5 text-[var(--status-repaired)]"
                                      aria-hidden="true"
                                    />
                                  ) : (
                                    <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                                  )}
                                </button>
                              </div>
                            )}
                          </div>

                          {toolTraces.length > 0 && (
                            <details className="mb-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 text-xs">
                              <summary className="flex cursor-pointer list-none items-center gap-2 px-3.5 py-2.5 font-medium text-[var(--text-secondary)]">
                                <Wrench
                                  className="h-3.5 w-3.5 text-[var(--accent)]"
                                  aria-hidden="true"
                                />
                                <span className="tabular-nums">
                                  思考与检索轨迹 · 已执行 {toolTraces.length} 步工具检索
                                </span>
                                <ChevronDown
                                  className="ml-auto h-3.5 w-3.5 text-[var(--text-muted)]"
                                  aria-hidden="true"
                                />
                              </summary>
                              <ol className="space-y-2 border-t border-[var(--border-subtle)] px-4 py-3 font-mono text-[11px] text-[var(--text-muted)]">
                                {toolTraces.map((t, i) => (
                                  <li key={i} className="relative flex items-start gap-2.5">
                                    <span className="mt-0.5 flex h-4.5 w-4.5 shrink-0 items-center justify-center rounded-full bg-[var(--accent-soft)] text-[9px] font-bold text-[var(--accent-text-soft)] tabular-nums">
                                      {i + 1}
                                    </span>
                                    <span className="break-all leading-relaxed">
                                      <strong className="text-[var(--text-primary)]">{t.name}</strong>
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

            {errorMsg && (
              <div
                role="alert"
                className="mx-auto mb-2 w-full max-w-[820px] rounded-xl border border-[var(--status-error-border)] bg-[var(--status-error-soft)] px-4 py-2 text-xs text-[var(--status-error)]"
              >
                {errorMsg}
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
            selectedCitationIndex={selectedCitationIndex}
            onScrollBackToAnswer={scrollBackToAnswer}
            onClose={() => setDrawerOpen(false)}
          />
        </div>
      )}
    </div>
  );
};
