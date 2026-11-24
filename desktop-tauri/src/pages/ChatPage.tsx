import React, { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  FileSearch,
  MessageSquarePlus,
  Send,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import { apiClient } from "../api/client";
import { buildAssetUrl } from "../api/tauriBridge";
import type { ChatTraceStep, DocumentItem } from "../api/types";
import { MarkdownRenderer } from "../components/MarkdownRenderer";
import { useAppStore } from "../store/useAppStore";

interface ChatMessageItem {
  id: string;
  role: "user" | "assistant";
  content: string;
  traces?: ChatTraceStep[];
  outcome?: string | null;
}

export const ChatPage: React.FC = () => {
  const { activeKb, connection, navigateToWikiPage } = useAppStore();
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Right-side On-Demand Source Verification Drawer (strictly per-page for 300-500p PDFs)
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [selectedDoc, setSelectedDoc] = useState<DocumentItem | null>(null);
  const [sourcePage, setSourcePage] = useState(1);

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

  const sourcePageQuery = useQuery({
    queryKey: ["doc-source-page", activeKb, selectedDoc?.hash, sourcePage],
    queryFn: () =>
      apiClient.readDocumentSource({
        kb: activeKb,
        hash: selectedDoc!.hash,
        pages: `${sourcePage}-${sourcePage}`,
      }),
    enabled: Boolean(drawerOpen && activeKb && selectedDoc),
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
    await apiClient.deleteChatSession(activeKb, sessionId, version);
    if (activeSessionId === sessionId) {
      setActiveSessionId(null);
      setMessages([]);
    }
    void sessionsQuery.refetch();
  };

  const totalPages = sourcePageQuery.data?.pages ?? selectedDoc?.pages ?? 1;

  return (
    <div className="flex h-full min-h-0 gap-4">
      {/* Left: Sessions List */}
      <div className="flex w-60 shrink-0 flex-col rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900/70">
        <div className="flex items-center justify-between border-b border-slate-200 p-3 dark:border-slate-800">
          <span className="text-xs font-semibold">历史会话</span>
          <button
            type="button"
            onClick={() => {
              setActiveSessionId(null);
              setMessages([]);
            }}
            className="inline-flex items-center gap-1 rounded-lg bg-sky-500/15 px-2 py-1 text-[11px] font-medium text-sky-700 hover:bg-sky-500/25 dark:text-sky-300"
          >
            <MessageSquarePlus className="h-3.5 w-3.5" />
            新对话
          </button>
        </div>

        <div className="flex-1 space-y-1 overflow-y-auto p-2">
          {(sessionsQuery.data?.sessions ?? []).length === 0 ? (
            <p className="p-2 text-xs text-slate-400">暂无历史会话</p>
          ) : (
            sessionsQuery.data?.sessions.map((s) => (
              <div
                key={s.id}
                className={`group flex items-center justify-between rounded-lg px-2.5 py-2 text-xs ${
                  activeSessionId === s.id
                    ? "bg-sky-500/15 text-sky-700 dark:text-sky-300"
                    : "hover:bg-slate-100 dark:hover:bg-slate-800/70"
                }`}
              >
                <button
                  type="button"
                  onClick={() => void handleLoadSession(s.id)}
                  className="min-w-0 flex-1 text-left"
                >
                  <div className="truncate font-medium">{s.title || s.id}</div>
                  <div className="text-[10px] text-slate-400">{s.turn_count} 轮</div>
                </button>
                <button
                  type="button"
                  onClick={() => void handleDeleteSession(s.id, s.version)}
                  aria-label="删除会话"
                  className="opacity-0 transition group-hover:opacity-100"
                >
                  <Trash2 className="h-3.5 w-3.5 text-rose-500" />
                </button>
              </div>
            ))
          )}
        </div>
      </div>

      {/* Center: Streamed Conversation */}
      <div className="flex min-w-0 flex-1 flex-col rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900/70">
        <div className="flex items-center justify-between border-b border-slate-200 px-4 py-2.5 dark:border-slate-800">
          <div className="text-xs font-semibold">
            知识库对话 {activeKb ? `· ${activeKb}` : ""}
          </div>
          <button
            type="button"
            onClick={() => {
              setDrawerOpen((prev) => !prev);
              if (!selectedDoc && docsQuery.data?.documents.length) {
                setSelectedDoc(docsQuery.data.documents[0]);
                setSourcePage(1);
              }
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            <FileSearch className="h-3.5 w-3.5 text-sky-500" />
            原文核对抽屉
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-4">
          {messages.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center text-center text-xs text-slate-400">
              <p className="text-sm font-medium text-slate-600 dark:text-slate-300">
                基于 PageIndex 树索引与 Wiki 知识库提问
              </p>
              <p className="mt-1">
                回答支持流式展示、折叠工具调用轨迹与右侧按页按需翻页核对原文。
              </p>
            </div>
          ) : (
            messages.map((msg) => (
              <div
                key={msg.id}
                className={`flex flex-col ${msg.role === "user" ? "items-end" : "items-start"}`}
              >
                <div
                  className={`max-w-3xl rounded-2xl px-4 py-3 text-xs ${
                    msg.role === "user"
                      ? "bg-sky-600 text-white"
                      : "w-full border border-slate-200 bg-slate-50/80 dark:border-slate-800 dark:bg-slate-950/50"
                  }`}
                >
                  {/* Collapsible Tool Trace */}
                  {msg.traces && msg.traces.filter((t) => t.kind === "tool").length > 0 && (
                    <details className="mb-2.5 rounded-lg border border-slate-200 bg-white/80 p-2 text-[11px] dark:border-slate-800 dark:bg-slate-900">
                      <summary className="flex cursor-pointer items-center gap-1.5 font-medium text-slate-600 dark:text-slate-300">
                        <Wrench className="h-3 w-3 text-sky-500" />
                        <span>
                          已调用 {msg.traces.filter((t) => t.kind === "tool").length} 个检索工具
                        </span>
                        <ChevronDown className="ml-auto h-3 w-3" />
                      </summary>
                      <ul className="mt-2 space-y-1 font-mono text-[10px] text-slate-500">
                        {msg.traces
                          .filter((t) => t.kind === "tool")
                          .map((t, i) => (
                            <li key={i} className="truncate">
                              {t.name}({t.arguments || ""})
                            </li>
                          ))}
                      </ul>
                    </details>
                  )}

                  {msg.role === "user" ? (
                    <div className="whitespace-pre-wrap leading-relaxed">{msg.content}</div>
                  ) : (
                    <MarkdownRenderer
                      content={msg.content || (streaming ? "正在思考与检索..." : "")}
                      kb={activeKb}
                      apiBaseUrl={connection?.baseUrl}
                      onWikilinkClick={(target) => navigateToWikiPage(target)}
                    />
                  )}

                  {msg.outcome && (
                    <div className="mt-2 flex items-center gap-2 border-t border-slate-200/70 pt-2 text-[10px] text-slate-500 dark:border-slate-800">
                      <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-emerald-700 dark:text-emerald-300">
                        证据状态：{msg.outcome}
                      </span>
                      <button
                        type="button"
                        onClick={() => setDrawerOpen(true)}
                        className="text-sky-600 hover:underline dark:text-sky-400"
                      >
                        核对原文出处
                      </button>
                    </div>
                  )}
                </div>
              </div>
            ))
          )}
        </div>

        {errorMsg && (
          <div className="border-t border-rose-500/30 bg-rose-500/10 px-4 py-1.5 text-xs text-rose-600 dark:text-rose-300">
            {errorMsg}
          </div>
        )}

        <form
          onSubmit={(e) => void handleSend(e)}
          className="flex items-center gap-2 border-t border-slate-200 p-3 dark:border-slate-800"
        >
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={activeKb ? "输入问题，按 Enter 发送..." : "请先选择知识库"}
            disabled={!activeKb || streaming}
            className="flex-1 rounded-xl border border-slate-300 bg-transparent px-3.5 py-2 text-xs outline-none focus:border-sky-500 dark:border-slate-700"
          />
          <button
            type="submit"
            disabled={!activeKb || streaming || !input.trim()}
            className="inline-flex items-center gap-1.5 rounded-xl bg-sky-600 px-4 py-2 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-40"
          >
            <Send className="h-3.5 w-3.5" />
            发送
          </button>
        </form>
      </div>

      {/* Right Drawer: On-Demand Per-Page Source Verification */}
      {drawerOpen && (
        <div className="flex w-80 shrink-0 flex-col rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900/70">
          <div className="flex items-center justify-between border-b border-slate-200 px-3 py-2.5 dark:border-slate-800">
            <span className="text-xs font-semibold">原文按页核对（低内存防线）</span>
            <button
              type="button"
              onClick={() => setDrawerOpen(false)}
              className="rounded p-1 hover:bg-slate-100 dark:hover:bg-slate-800"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>

          <div className="space-y-2 border-b border-slate-200 p-3 dark:border-slate-800">
            <select
              aria-label="选择原文档"
              value={selectedDoc?.hash ?? ""}
              onChange={(e) => {
                const found =
                  docsQuery.data?.documents.find((d) => d.hash === e.target.value) ?? null;
                setSelectedDoc(found);
                setSourcePage(1);
              }}
              className="w-full rounded-lg border border-slate-300 bg-transparent px-2 py-1.5 text-xs dark:border-slate-700"
            >
              <option value="">选择已入库文档...</option>
              {(docsQuery.data?.documents ?? []).map((doc) => (
                <option key={doc.hash} value={doc.hash}>
                  {doc.name} {doc.pages ? `(${doc.pages}页)` : ""}
                </option>
              ))}
            </select>

            <div className="flex items-center justify-between text-xs">
              <button
                type="button"
                disabled={sourcePage <= 1}
                onClick={() => setSourcePage((p) => Math.max(1, p - 1))}
                className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 disabled:opacity-40 dark:border-slate-700"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
                上一页
              </button>
              <span className="font-mono text-[11px]">
                第 {sourcePage} / {Math.max(1, totalPages)} 页
              </span>
              <button
                type="button"
                disabled={sourcePage >= totalPages}
                onClick={() => setSourcePage((p) => Math.min(totalPages, p + 1))}
                className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 disabled:opacity-40 dark:border-slate-700"
              >
                下一页
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          <div className="flex-1 space-y-3 overflow-y-auto p-3 text-xs">
            {sourcePageQuery.isLoading ? (
              <div className="text-slate-400">正在按页加载原文...</div>
            ) : sourcePageQuery.data ? (
              <>
                {(sourcePageQuery.data.images ?? []).map((img, idx) =>
                  img.path &&
                  sourcePageQuery.data?.source_id &&
                  sourcePageQuery.data?.unit_revision_id ? (
                    <img
                      key={idx}
                      src={buildAssetUrl(
                        "/api/v1/document/source-image",
                        {
                          kb: activeKb,
                          source_id: sourcePageQuery.data.source_id,
                          unit_revision_id: sourcePageQuery.data.unit_revision_id,
                          path: img.path,
                        },
                        connection?.baseUrl,
                      )}
                      alt={img.caption || `Page ${sourcePage}`}
                      className="w-full rounded-lg border border-slate-200 dark:border-slate-700"
                    />
                  ) : null,
                )}
                <pre className="whitespace-pre-wrap font-sans text-xs leading-relaxed text-slate-700 dark:text-slate-300">
                  {sourcePageQuery.data.content || "该页无提取文本"}
                </pre>
              </>
            ) : (
              <div className="text-slate-400">请选择一篇文档以按页加载核对。</div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
