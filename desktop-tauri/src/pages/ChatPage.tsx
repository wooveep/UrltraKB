import React, { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ChevronDown,
  FileSearch,
  MessageSquare,
  MessageSquarePlus,
  Send,
  Sparkles,
  Trash2,
  Wrench,
} from "lucide-react";
import { apiClient } from "../api/client";
import type { ChatTraceStep, DocumentItem } from "../api/types";
import { MarkdownRenderer } from "../components/MarkdownRenderer";
import { SourceVerificationDrawer } from "../components/SourceVerificationDrawer";
import { Badge, Button, EmptyState } from "../components/ui";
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

export const ChatPage: React.FC = () => {
  const { activeKb, connection, navigateToWikiPage, pushToast } = useAppStore();
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Right-side On-Demand Source & Citation Verification Drawer
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [selectedDoc, setSelectedDoc] = useState<DocumentItem | null>(null);
  const [sourcePage, setSourcePage] = useState(1);
  const [anchorMessageId, setAnchorMessageId] = useState<string | null>(null);
  const [anchorMessageContent, setAnchorMessageContent] = useState("");
  const [selectedCitationIndex, setSelectedCitationIndex] = useState<number | null>(null);

  const messageRefs = useRef<Record<string, HTMLDivElement | null>>({});

  const sessionsQuery = useQuery({
    queryKey: ["chat-sessions", activeKb],
    queryFn: () => apiClient.listChatSessions(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const docsQuery = useQuery({
    queryKey: ["kb-docs", activeKb],
    queryFn: () => apiClient.listDocuments(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const handleLoadSession = async (sessionId: string) => {
    if (!activeKb) return;
    setActiveSessionId(sessionId);
    setErrorMsg(null);
    try {
      const loaded = await apiClient.loadChatSession(activeKb, sessionId);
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
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "加载历史会话失败");
    }
  };

  useEffect(() => {
    setActiveSessionId(null);
    setMessages([]);
  }, [activeKb]);

  const openVerificationDrawer = (msg?: ChatMessageItem, citationNum?: number) => {
    if (msg) {
      setAnchorMessageId(msg.id);
      setAnchorMessageContent(msg.content);
    }
    setSelectedCitationIndex(citationNum ?? null);
    setDrawerOpen(true);
    if (!selectedDoc && docsQuery.data?.documents.length) {
      setSelectedDoc(docsQuery.data.documents[0]);
    }
    if (citationNum && citationNum >= 1) {
      setSourcePage(citationNum);
    }
  };

  const scrollBackToAnswer = () => {
    if (!anchorMessageId) return;
    const node = messageRefs.current[anchorMessageId];
    node?.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    const prompt = input.trim();
    if (!prompt || !activeKb || streaming) return;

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
    setStreaming(true);

    try {
      await apiClient.streamChat(
        { kb: activeKb, message: prompt, session_id: activeSessionId },
        {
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
            if (finalData.session_id) setActiveSessionId(finalData.session_id);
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
      void sessionsQuery.refetch();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "发送消息失败");
    } finally {
      setStreaming(false);
    }
  };

  const handleDeleteSession = async (sessionId: string, version?: string) => {
    if (!activeKb) return;
    try {
      await apiClient.deleteChatSession(activeKb, sessionId, version);
      if (activeSessionId === sessionId) {
        setActiveSessionId(null);
        setMessages([]);
      }
      void sessionsQuery.refetch();
      pushToast({ title: "会话已删除", tone: "info" });
    } catch (err) {
      pushToast({
        title: "删除会话失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    }
  };

  return (
    <div className="flex h-full min-h-0 gap-3">
      {/* Left: Sessions Rail */}
      <aside
        aria-label="历史对话列表"
        className="ukb-card flex w-58 shrink-0 flex-col overflow-hidden rounded-xl"
      >
        <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-3 py-2.5">
          <span className="text-xs font-semibold text-[var(--text-primary)]">会话历史</span>
          <Button
            variant="subtle"
            size="xs"
            icon={<MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />}
            onClick={() => {
              setActiveSessionId(null);
              setMessages([]);
            }}
          >
            新对话
          </Button>
        </div>

        <div className="flex-1 space-y-1 overflow-y-auto p-2">
          {(sessionsQuery.data?.sessions ?? []).length === 0 ? (
            <p className="p-3 text-center text-xs text-[var(--text-muted)]">暂无历史会话</p>
          ) : (
            sessionsQuery.data?.sessions.map((s) => {
              const active = activeSessionId === s.id;
              return (
                <div
                  key={s.id}
                  className={`group flex items-center justify-between gap-1 rounded-lg px-2.5 py-2 text-xs transition-colors ${
                    active
                      ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                      : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => void handleLoadSession(s.id)}
                    className="min-w-0 flex-1 cursor-pointer text-left"
                  >
                    <div className="truncate font-medium">{s.title || s.id}</div>
                    <div className="mt-0.5 text-[10px] text-[var(--text-muted)] tabular-nums">
                      {s.turn_count} 轮对话
                    </div>
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDeleteSession(s.id, s.version)}
                    aria-label={`删除会话 ${s.title || s.id}`}
                    className="inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-[var(--text-muted)] opacity-0 transition-opacity hover:bg-[var(--status-error-soft)] hover:text-[var(--status-error)] group-hover:opacity-100 focus-visible:opacity-100"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>
              );
            })
          )}
        </div>
      </aside>

      {/* Center: Editorial Streamed Conversation */}
      <div className="ukb-card flex min-w-0 flex-1 flex-col overflow-hidden rounded-xl">
        <div className="flex items-center justify-between border-b border-[var(--border-subtle)] bg-[var(--bg-elevated)]/35 px-4 py-2.5">
          <div className="flex items-center gap-2">
            <MessageSquare className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
            <h1 className="text-xs font-semibold text-[var(--text-primary)]">
              知识库问答 {activeKb ? `· ${activeKb}` : ""}
            </h1>
          </div>
          <Button
            variant={drawerOpen ? "subtle" : "secondary"}
            size="xs"
            icon={<FileSearch className="h-3.5 w-3.5" aria-hidden="true" />}
            onClick={() => {
              if (drawerOpen) setDrawerOpen(false);
              else openVerificationDrawer();
            }}
          >
            原文核对抽屉
          </Button>
        </div>

        {/* Messages Feed */}
        <div className="flex-1 overflow-y-auto px-5 py-6">
          {messages.length === 0 ? (
            <div className="mx-auto flex h-full max-w-lg items-center justify-center">
              <EmptyState
                icon={<Sparkles className="h-5 w-5" aria-hidden="true" />}
                title="基于 PageIndex 树索引与 Wiki 知识库提问"
                description="支持流式推理回答、可折叠 Agent 检索工具轨迹、以及点击出处编号 [1] 滑出右侧原文引文核验抽屉。"
              />
            </div>
          ) : (
            <div className="mx-auto max-w-[72ch] space-y-6">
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
                      <div className="max-w-[82%] rounded-2xl rounded-tr-sm border border-[var(--accent-border)] bg-[var(--accent-soft)] px-4 py-2.5 text-sm leading-relaxed text-[var(--text-primary)]">
                        <div className="whitespace-pre-wrap">{msg.content}</div>
                      </div>
                    ) : (
                      <div className="w-full space-y-2.5">
                        {toolTraces.length > 0 && (
                          <details className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/55 text-xs">
                            <summary className="flex cursor-pointer list-none items-center gap-2 px-3 py-2 font-medium text-[var(--text-secondary)]">
                              <Wrench
                                className="h-3.5 w-3.5 text-[var(--accent)]"
                                aria-hidden="true"
                              />
                              <span className="tabular-nums">
                                检索轨迹 · 已调用 {toolTraces.length} 个工具
                              </span>
                              <ChevronDown
                                className="ml-auto h-3.5 w-3.5 text-[var(--text-muted)]"
                                aria-hidden="true"
                              />
                            </summary>
                            <ol className="space-y-1.5 border-t border-[var(--border-subtle)] px-3.5 py-2.5 font-mono text-[11px] text-[var(--text-muted)]">
                              {toolTraces.map((t, i) => (
                                <li key={i} className="flex items-start gap-2">
                                  <span className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-[var(--bg-surface)] text-[9px] font-semibold text-[var(--text-secondary)] tabular-nums">
                                    {i + 1}
                                  </span>
                                  <span className="break-all">
                                    <strong className="text-[var(--text-primary)]">{t.name}</strong>
                                    ({t.arguments || ""})
                                  </span>
                                </li>
                              ))}
                            </ol>
                          </details>
                        )}

                        <div className="pl-0.5">
                          <MarkdownRenderer
                            content={msg.content || (streaming ? "正在检索知识库并组织回答..." : "")}
                            kb={activeKb}
                            apiBaseUrl={connection?.baseUrl}
                            enableCitations
                            onWikilinkClick={(target) => navigateToWikiPage(target)}
                            onCitationClick={(num) => openVerificationDrawer(msg, num)}
                          />
                        </div>

                        {msg.outcome && (
                          <div className="flex flex-wrap items-center gap-2.5 border-t border-[var(--border-subtle)] pt-2 text-[11px]">
                            <Badge tone={outcomeMeta?.tone ?? "neutral"} dot>
                              {outcomeMeta ? outcomeMeta.label : msg.outcome}
                            </Badge>
                            <button
                              type="button"
                              onClick={() => openVerificationDrawer(msg)}
                              className="inline-flex cursor-pointer items-center gap-1 font-medium text-[var(--accent)] hover:underline"
                            >
                              <FileSearch className="h-3 w-3" aria-hidden="true" />
                              核对原文出处
                            </button>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {errorMsg && (
          <div
            role="alert"
            className="border-t border-[var(--status-error-border)] bg-[var(--status-error-soft)] px-4 py-2 text-xs text-[var(--status-error)]"
          >
            {errorMsg}
          </div>
        )}

        {/* Composer */}
        <form
          onSubmit={(e) => void handleSend(e)}
          className="border-t border-[var(--border-subtle)] bg-[var(--bg-elevated)]/30 p-3"
        >
          <div className="mx-auto flex max-w-[72ch] items-center gap-2 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] p-1.5 focus-within:border-[var(--accent)]">
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder={activeKb ? "基于当前知识库提问，按 Enter 发送..." : "请先选择知识库"}
              aria-label="输入问题"
              disabled={!activeKb || streaming}
              className="flex-1 bg-transparent px-2.5 py-1.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
            />
            <Button
              type="submit"
              variant="primary"
              size="sm"
              loading={streaming}
              disabled={!activeKb || !input.trim()}
              icon={<Send className="h-3.5 w-3.5" aria-hidden="true" />}
            >
              发送
            </Button>
          </div>
        </form>
      </div>

      {drawerOpen && (
        <SourceVerificationDrawer
          activeKb={activeKb}
          apiBaseUrl={connection?.baseUrl}
          documents={docsQuery.data?.documents ?? []}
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
      )}
    </div>
  );
};
