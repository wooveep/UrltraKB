import React, { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  Download,
  Info,
  Library,
  Loader2,
  MessageSquare,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  PenTool,
  Plus,
  RefreshCw,
  Search,
  Settings,
  Sun,
  Trash2,
  UploadCloud,
} from "lucide-react";
import { apiClient } from "../api/client";
import type { StreamConnectionState } from "../api/events";
import type { KbSummaryItem, NavSection, SidecarConnection } from "../api/types";
import { useAppStore, type TaskStatusCapsule } from "../store/useAppStore";
import { chatThreadKey, useChatStore } from "../store/useChatStore";
import { formatModShortcut } from "../utils/shortcuts";
import { KbSwitcherDropdown } from "./KbSwitcherDropdown";
import { Kbd } from "./ui";

export interface SidebarNavProps {
  collapsed: boolean;
  onToggleCollapsed: () => void;
  activeNav: NavSection;
  kbs: KbSummaryItem[];
  activeKb: string;
  onSelectKb: (kbName: string) => void;
  onOpenCreateKb: () => void;
  onOpenNativeDir: () => void;
  onOpenDiagnose: () => void;
  onOpenAbout: () => void;
  capsule: TaskStatusCapsule;
  connection: SidecarConnection | null;
  sseState: StreamConnectionState;
  restartingSidecar: boolean;
  onRestartSidecar: () => void;
}

export const SidebarNav: React.FC<SidebarNavProps> = ({
  collapsed,
  onToggleCollapsed,
  activeNav,
  kbs,
  activeKb,
  onSelectKb,
  onOpenCreateKb,
  onOpenNativeDir,
  onOpenDiagnose,
  onOpenAbout,
  capsule,
  connection,
  sseState,
  restartingSidecar,
  onRestartSidecar,
}) => {
  const {
    theme,
    toggleTheme,
    setActiveNav,
    openLibrarySpace,
    startNewChat,
    activeChatSessionId,
    setActiveChatSessionId,
    setTaskDrawerOpen,
    setQuickImportOpen,
    setCommandPaletteOpen,
    runtimeEnv,
    pushToast,
  } = useAppStore();

  const modK = formatModShortcut("K", runtimeEnv?.os);
  const modN = formatModShortcut("N", runtimeEnv?.os);
  const modI = formatModShortcut("I", runtimeEnv?.os);
  const modB = formatModShortcut("B", runtimeEnv?.os);
  const modComma = formatModShortcut(",", runtimeEnv?.os);

  const queryClient = useQueryClient();
  const [kbMenuOpen, setKbMenuOpen] = useState(false);
  const kbMenuRef = useRef<HTMLDivElement | null>(null);

  const sessionsQuery = useQuery({
    queryKey: ["chat-sessions", activeKb],
    queryFn: () => apiClient.listChatSessions(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const sessions = sessionsQuery.data?.sessions ?? [];
  const threadsByKey = useChatStore((s) => s.threadsByKey);
  const activeDraftKey = useChatStore((s) =>
    activeKb ? (s.activeDraftKeyByKb[activeKb] ?? null) : null,
  );

  const runningChatsCount = Object.values(threadsByKey).filter((t) => t.activeRun !== null).length;
  const threadBySessionId = new Map(
    Object.values(threadsByKey)
      .filter((t) => t.kb === activeKb && t.sessionId)
      .map((t) => [t.sessionId as string, t]),
  );
  const serverSessionIds = new Set(sessions.map((s) => s.id));
  const liveOnlyThreads = Object.values(threadsByKey)
    .filter(
      (t) =>
        t.kb === activeKb &&
        t.messages.length > 0 &&
        (!t.sessionId || !serverSessionIds.has(t.sessionId)) &&
        (t.activeRun !== null || t.unreadStatus !== null),
    )
    .sort((a, b) => b.updatedAt - a.updatedAt);

  React.useEffect(() => {
    if (!kbMenuOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (kbMenuRef.current && e.target instanceof Node && !kbMenuRef.current.contains(e.target)) {
        setKbMenuOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setKbMenuOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [kbMenuOpen]);

  const isChatActive = activeNav === "chat" || activeNav === "overview";
  const isLibraryActive =
    activeNav === "import" ||
    activeNav === "wiki" ||
    activeNav === "graph" ||
    activeNav === "lint";
  const isStudioActive = activeNav === "studio";
  const isSettingsActive = activeNav === "settings";

  const alertCount = capsule.softWarnings + capsule.deferredPages + capsule.failed;
  const sseStatusMeta =
    connection?.online && sseState === "connected"
      ? {
          dot: "bg-[var(--status-repaired)]",
          ring: "ring-[var(--status-repaired-soft)]",
          label: "Sidecar 在线 · 实时通道就绪",
          pulse: false,
        }
      : connection?.online
        ? {
            dot: "bg-[var(--accent)]",
            ring: "ring-[var(--accent-soft)]",
            label: "Sidecar 在线 · 正在连接事件流",
            pulse: true,
          }
        : {
            dot: "bg-[var(--status-warning)]",
            ring: "ring-[var(--status-warning-soft)]",
            label: "Sidecar 离线 · 点击重连",
            pulse: true,
          };

  const handleDeleteSession = async (sessionId: string, version?: string) => {
    if (!activeKb) return;
    try {
      useChatStore.getState().removeSession(activeKb, sessionId);
      await apiClient.deleteChatSession(activeKb, sessionId, version);
      if (activeChatSessionId === sessionId) {
        startNewChat();
      }
      await queryClient.invalidateQueries({ queryKey: ["chat-sessions", activeKb] });
      pushToast({ title: "对话已删除", tone: "info" });
    } catch (err) {
      pushToast({
        title: "删除对话失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    }
  };

  const handleExportSession = async (sessionId: string, title: string) => {
    if (!activeKb) return;
    try {
      const loaded = await apiClient.loadChatSession(activeKb, sessionId);
      const lines: string[] = [`# ${loaded.title || title}`, ""];
      for (let i = 0; i < loaded.user_turns.length; i++) {
        lines.push(`## 提问 ${i + 1}`, "", loaded.user_turns[i], "");
        if (loaded.assistant_texts[i] !== undefined) {
          lines.push(`### UltraKB 回答`, "", loaded.assistant_texts[i], "");
        }
      }
      const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${(loaded.title || sessionId).replace(/[^\w\u4e00-\u9fa5-]+/g, "-")}.md`;
      a.click();
      URL.revokeObjectURL(url);
      pushToast({ title: "已导出对话为 Markdown", tone: "success" });
    } catch (err) {
      pushToast({
        title: "导出对话失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    }
  };

  return (
    <aside
      aria-label="主侧边栏"
      className={`ukb-sidebar-glass ukb-panel-transition flex shrink-0 flex-col border-r border-[var(--border-divider)] ${
        collapsed ? "w-16" : "w-68"
      }`}
    >
      {/* Top Brand + Collapse + KB Workspace Selector */}
      <div className={`space-y-3 p-3.5 ${collapsed ? "px-2" : "px-4"}`}>
        <div className={`flex items-center ${collapsed ? "flex-col gap-2" : "justify-between gap-2"}`}>
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="ukb-brand-mark flex h-7.5 w-7.5 shrink-0 items-center justify-center rounded-[7px] font-mono text-[0.8125rem] font-semibold">
              U
            </div>
            {!collapsed && (
              <div className="flex min-w-0 items-baseline gap-1.5">
                <span className="text-[0.9375rem] font-semibold tracking-[-0.02em] text-[var(--text-primary)]">
                  UltraKB
                </span>
                <span className="font-mono text-xs text-[var(--text-muted)]">2.0</span>
              </div>
            )}
          </div>

          <div className="flex shrink-0 items-center gap-1">
            {!collapsed && (
              <button
                type="button"
                onClick={() => setCommandPaletteOpen(true)}
                aria-label="打开全局命令面板"
                title={`命令面板 (${modK})`}
                className="ukb-field inline-flex min-h-8 cursor-pointer items-center gap-1 rounded-lg px-2 text-xs font-medium text-[var(--text-muted)] hover:text-[var(--text-primary)]"
              >
                <Search className="h-3.5 w-3.5" aria-hidden="true" />
                <Kbd className="border-0 bg-transparent px-0 py-0 shadow-none">{modK}</Kbd>
              </button>
            )}
            <button
              type="button"
              onClick={onToggleCollapsed}
              aria-label={collapsed ? "展开侧边栏" : "折叠侧边栏"}
              aria-expanded={!collapsed}
              title={`${collapsed ? "展开侧边栏" : "折叠侧边栏"} (${modB})`}
              className="inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            >
              {collapsed ? (
                <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
              ) : (
                <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
              )}
            </button>
          </div>
        </div>

        {/* Unified KB Workspace Selector */}
        <KbSwitcherDropdown
          open={kbMenuOpen}
          onToggle={() => setKbMenuOpen((prev) => !prev)}
          onClose={() => setKbMenuOpen(false)}
          containerRef={kbMenuRef}
          kbs={kbs}
          activeKb={activeKb}
          compact={collapsed}
          onSelectKb={onSelectKb}
          onOpenCreateKb={onOpenCreateKb}
          onOpenNativeDir={onOpenNativeDir}
          onOpenDiagnose={onOpenDiagnose}
        />

        {/* Airy Dual Actions: Frosted New Chat + Seamless Ghost Import */}
        <div className={collapsed ? "flex flex-col gap-1.5" : "grid grid-cols-2 gap-1.5"}>
          <button
            type="button"
            onClick={startNewChat}
            title={`新建对话 (${modN})`}
            className={`ukb-btn ukb-btn-secondary ukb-interactive inline-flex min-h-9 cursor-pointer items-center justify-center gap-1.5 rounded-[10px] text-sm font-medium ${
              collapsed ? "w-full px-0" : "px-3"
            }`}
          >
            <Plus className="h-4 w-4 shrink-0 text-[var(--accent)]" aria-hidden="true" />
            {!collapsed && <span className="truncate">新建对话</span>}
          </button>

          <button
            type="button"
            onClick={() => setQuickImportOpen(true)}
            title={`导入资料 (${modI})`}
            className={`ukb-btn ukb-btn-ghost ukb-interactive inline-flex min-h-9 cursor-pointer items-center justify-center gap-1.5 rounded-[10px] text-sm font-medium ${
              collapsed ? "w-full px-0" : "px-3"
            }`}
          >
            <UploadCloud className="h-4 w-4 shrink-0 text-[var(--text-muted)]" aria-hidden="true" />
            {!collapsed && <span className="truncate">导入资料</span>}
          </button>
        </div>
      </div>

      {/* 3 Core Spaces */}
      <nav aria-label="核心空间导航" className={`space-y-1 ${collapsed ? "px-2" : "px-3"}`}>
        {(
          [
            {
              id: "chat",
              label: "对话",
              active: isChatActive,
              icon: MessageSquare,
              onClick: () => setActiveNav("chat"),
              badge: runningChatsCount > 0 ? runningChatsCount : undefined,
              pulsingBadge: runningChatsCount > 0,
            },
            {
              id: "library",
              label: "知识空间",
              active: isLibraryActive,
              icon: Library,
              onClick: () => openLibrarySpace(),
              badge: capsule.deferredPages > 0 ? capsule.deferredPages : undefined,
            },
            {
              id: "studio",
              label: "创作工坊",
              active: isStudioActive,
              icon: PenTool,
              onClick: () => setActiveNav("studio"),
            },
          ] as const
        ).map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              type="button"
              onClick={item.onClick}
              aria-current={item.active ? "page" : undefined}
              title={collapsed ? item.label : undefined}
              className={`ukb-interactive flex min-h-8.5 w-full cursor-pointer items-center gap-2.5 rounded-[8px] px-2.5 py-1.5 text-sm font-medium ${
                collapsed ? "justify-center px-0" : ""
              } ${
                item.active
                  ? "bg-[var(--bg-active)] text-[var(--text-primary)]"
                  : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              }`}
            >
              <Icon
                className={`h-4 w-4 shrink-0 ${item.active ? "text-[var(--text-primary)]" : "text-[var(--text-muted)]"}`}
                aria-hidden="true"
              />
              {!collapsed && <span className="truncate">{item.label}</span>}
              {!collapsed && "badge" in item && item.badge ? (
                <span className="ml-auto inline-flex items-center gap-1 rounded-[5px] bg-[var(--accent-soft)] px-1.5 py-0.5 font-mono text-xs font-medium text-[var(--accent-text-soft)] tabular-nums">
                  {"pulsingBadge" in item && item.pulsingBadge && (
                    <span
                      className="h-1.5 w-1.5 rounded-full bg-[var(--accent)] ukb-motion-pulse"
                      aria-hidden="true"
                    />
                  )}
                  {item.badge}
                </span>
              ) : null}
            </button>
          );
        })}
      </nav>

      {/* Recent Conversations List (Middle-Lower Area) */}
      <div className="mt-4 flex min-h-0 flex-1 flex-col overflow-hidden">
        {!collapsed && (
          <>
            <div className="flex items-center justify-between px-4 pb-2 text-xs font-medium tracking-wide text-[var(--text-muted)]">
              <span>近期对话</span>
              <span className="font-mono tabular-nums">
                {sessions.length + liveOnlyThreads.length}
              </span>
            </div>
            <div className="flex-1 space-y-0.5 overflow-y-auto px-3 pb-2">
              {!activeKb ? (
                <p className="px-2.5 py-3 text-[0.8125rem] text-[var(--text-muted)]">
                  选择知识库后显示对话记录
                </p>
              ) : sessions.length === 0 && liveOnlyThreads.length === 0 ? (
                <p className="px-2.5 py-3 text-[0.8125rem] text-[var(--text-muted)]">
                  暂无历史对话，开始你的第一个提问吧
                </p>
              ) : (
                <>
                  {liveOnlyThreads.map((t) => {
                    const selected =
                      isChatActive &&
                      (t.sessionId
                        ? activeChatSessionId === t.sessionId
                        : activeChatSessionId === null && activeDraftKey === t.key);
                    const isRunning = t.activeRun !== null;
                    return (
                      <div
                        key={t.key}
                        className={`ukb-interactive group flex items-center gap-1 rounded-xl px-2.5 py-2 text-sm ${
                          selected
                            ? "bg-[var(--bg-surface)] font-medium text-[var(--text-primary)] shadow-[var(--shadow-xs)]"
                            : "font-normal text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => {
                            useChatStore.getState().markThreadRead(t.key);
                            if (t.sessionId) {
                              setActiveChatSessionId(t.sessionId);
                              setActiveNav("chat");
                            } else {
                              useChatStore.getState().selectDraftThread(activeKb, t.key);
                            }
                          }}
                          className="min-w-0 flex-1 cursor-pointer text-left"
                        >
                          <div className="flex items-center gap-1.5">
                            {isRunning ? (
                              <Loader2
                                className="h-3.5 w-3.5 shrink-0 text-[var(--accent)] ukb-motion-spin"
                                aria-hidden="true"
                              />
                            ) : t.unreadStatus === "completed" ? (
                              <CheckCircle2
                                className="h-3.5 w-3.5 shrink-0 text-[var(--status-repaired)]"
                                aria-hidden="true"
                              />
                            ) : t.unreadStatus === "error" ? (
                              <AlertCircle
                                className="h-3.5 w-3.5 shrink-0 text-[var(--status-error)]"
                                aria-hidden="true"
                              />
                            ) : null}
                            <span className="truncate text-sm">{t.title || "新对话"}</span>
                          </div>
                          <div
                            className={`mt-0.5 text-xs font-normal ${
                              isRunning
                                ? "text-[var(--accent-text-soft)]"
                                : t.unreadStatus === "completed"
                                  ? "text-[var(--status-repaired)]"
                                  : t.unreadStatus === "error"
                                    ? "text-[var(--status-error)]"
                                    : "text-[var(--text-muted)]"
                            }`}
                          >
                            {isRunning
                              ? "回答中..."
                              : t.unreadStatus === "completed"
                                ? "已完成"
                                : t.unreadStatus === "error"
                                  ? "回答失败"
                                  : "1 轮对话"}
                          </div>
                        </button>
                      </div>
                    );
                  })}
                  {sessions.map((s) => {
                    const selected = isChatActive && activeChatSessionId === s.id;
                    const liveThread = threadBySessionId.get(s.id);
                    const isRunning = liveThread?.activeRun !== null && liveThread !== undefined;
                    const unreadStatus = isRunning ? null : (liveThread?.unreadStatus ?? null);
                    return (
                      <div
                        key={s.id}
                        className={`ukb-interactive group flex items-center gap-1 rounded-xl px-2.5 py-2 text-sm ${
                          selected
                            ? "bg-[var(--bg-surface)] font-medium text-[var(--text-primary)] shadow-[var(--shadow-xs)]"
                            : "font-normal text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => {
                            if (activeKb) {
                              useChatStore.getState().markThreadRead(chatThreadKey(activeKb, s.id));
                            }
                            setActiveChatSessionId(s.id);
                            setActiveNav("chat");
                          }}
                          className="min-w-0 flex-1 cursor-pointer text-left"
                        >
                          <div className="flex items-center gap-1.5">
                            {isRunning ? (
                              <Loader2
                                className="h-3.5 w-3.5 shrink-0 text-[var(--accent)] ukb-motion-spin"
                                aria-hidden="true"
                              />
                            ) : unreadStatus === "completed" ? (
                              <CheckCircle2
                                className="h-3.5 w-3.5 shrink-0 text-[var(--status-repaired)]"
                                aria-hidden="true"
                              />
                            ) : unreadStatus === "error" ? (
                              <AlertCircle
                                className="h-3.5 w-3.5 shrink-0 text-[var(--status-error)]"
                                aria-hidden="true"
                              />
                            ) : null}
                            <span className="truncate text-sm">{s.title || s.id}</span>
                          </div>
                          <div
                            className={`mt-0.5 text-xs font-normal tabular-nums ${
                              isRunning
                                ? "text-[var(--accent-text-soft)]"
                                : unreadStatus === "completed"
                                  ? "text-[var(--status-repaired)]"
                                  : unreadStatus === "error"
                                    ? "text-[var(--status-error)]"
                                    : "text-[var(--text-muted)]"
                            }`}
                          >
                            {isRunning
                              ? "回答中..."
                              : unreadStatus === "completed"
                                ? "已完成"
                                : unreadStatus === "error"
                                  ? "回答失败"
                                  : `${s.turn_count} 轮对话`}
                          </div>
                        </button>

                        <div className="ukb-hover-actions flex shrink-0 items-center gap-0.5">
                          <button
                            type="button"
                            onClick={() => void handleExportSession(s.id, s.title || s.id)}
                            aria-label={`导出对话 ${s.title || s.id}`}
                            title="导出为 Markdown"
                            className="inline-flex h-6.5 w-6.5 cursor-pointer items-center justify-center rounded-lg text-[var(--text-muted)] hover:bg-[var(--accent-soft)] hover:text-[var(--accent-text-soft)]"
                          >
                            <Download className="h-3.5 w-3.5" aria-hidden="true" />
                          </button>
                          <button
                            type="button"
                            onClick={() => void handleDeleteSession(s.id, s.version)}
                            aria-label={`删除对话 ${s.title || s.id}`}
                            title="删除对话"
                            className="inline-flex h-6.5 w-6.5 cursor-pointer items-center justify-center rounded-lg text-[var(--text-muted)] hover:bg-[var(--status-error-soft)] hover:text-[var(--status-error)]"
                          >
                            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </>
              )}
            </div>
          </>
        )}
      </div>

      {/* Bottom Area: Clean Borderless Footer with Soft Translucent Task Capsule */}
      <div className={`space-y-1.5 border-t border-[var(--border-divider)] p-3 ${collapsed ? "px-2" : "px-3.5"}`}>
        {/* Live Task Progress Capsule -> Opens Global Right TaskDiagnosticsDrawer */}
        <button
          type="button"
          onClick={() => setTaskDrawerOpen(true)}
          data-testid="task-status-capsule"
          title="打开全局任务与容错诊断抽屉"
          className={`ukb-interactive relative w-full cursor-pointer overflow-hidden rounded-xl bg-[var(--bg-surface)]/80 text-left shadow-[var(--shadow-xs)] hover:bg-[var(--bg-surface)] ${
            collapsed ? "flex min-h-9 items-center justify-center p-0" : "px-3 py-2"
          }`}
        >
          {capsule.running > 0 && (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute inset-x-0 bottom-0 h-0.5 overflow-hidden bg-[var(--accent-soft)]"
            >
              <span className="ukb-motion-shimmer block h-full w-1/2 rounded-full bg-[var(--accent)]" />
            </span>
          )}

          {collapsed ? (
            <div className="relative">
              <Activity
                className={`h-4 w-4 ${
                  capsule.running > 0 ? "text-[var(--accent)] ukb-motion-pulse" : "text-[var(--text-secondary)]"
                }`}
                aria-hidden="true"
              />
              {(capsule.running > 0 || alertCount > 0) && (
                <span className="absolute -right-2 -top-2 flex h-4 min-w-4 items-center justify-center rounded-full bg-[var(--accent)] px-1 text-xs font-medium text-white tabular-nums">
                  {capsule.running > 0 ? capsule.running : alertCount}
                </span>
              )}
            </div>
          ) : (
            <div className="flex items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-2">
                <Activity
                  className={`h-4 w-4 shrink-0 ${
                    capsule.running > 0
                      ? "text-[var(--accent)] ukb-motion-pulse"
                      : "text-[var(--text-muted)]"
                  }`}
                  aria-hidden="true"
                />
                <span className="truncate text-[0.8125rem] font-medium text-[var(--text-primary)] tabular-nums">
                  {capsule.running > 0 ? `正在编译 ${capsule.running} 项` : "任务与诊断"}
                </span>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                {capsule.deferredPages > 0 && (
                  <span className="rounded-full bg-[var(--status-deferred-soft)] px-2 py-0.5 text-xs font-medium text-[var(--status-deferred)] tabular-nums">
                    待补 {capsule.deferredPages}
                  </span>
                )}
                {capsule.failed > 0 && (
                  <span className="rounded-full bg-[var(--status-error-soft)] px-2 py-0.5 text-xs font-medium text-[var(--status-error)] tabular-nums">
                    {capsule.failed}
                  </span>
                )}
                {capsule.running === 0 && alertCount === 0 && (
                  <span className="text-xs font-medium text-[var(--text-muted)]">空闲</span>
                )}
              </div>
            </div>
          )}
        </button>

        {/* Settings + Sidecar Dot + Theme Quick Toggle */}
        <div
          className={`flex items-center ${
            collapsed ? "flex-col gap-1.5" : "justify-between gap-1.5"
          }`}
        >
          <button
            type="button"
            onClick={() => setActiveNav("settings")}
            aria-current={isSettingsActive ? "page" : undefined}
            title={`配置中心 (${modComma})`}
            className={`ukb-interactive flex min-h-9 cursor-pointer items-center gap-2 rounded-xl px-3 py-2 text-sm font-medium ${
              collapsed ? "w-full justify-center px-0" : "flex-1"
            } ${
              isSettingsActive
                ? "bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-[var(--shadow-xs)]"
                : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            }`}
          >
            <Settings
              className={`h-4 w-4 shrink-0 ${isSettingsActive ? "text-[var(--accent)]" : ""}`}
              aria-hidden="true"
            />
            {!collapsed && <span className="truncate">配置中心</span>}
          </button>

          <div className={`flex items-center gap-1 ${collapsed ? "flex-col" : ""}`}>
            <button
              type="button"
              onClick={onOpenAbout}
              aria-label="关于 UltraKB · 源码与许可"
              title="关于 UltraKB · 源码与许可"
              className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-xl text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            >
              <Info className="h-4 w-4" aria-hidden="true" />
            </button>
            <button
              type="button"
              onClick={onRestartSidecar}
              aria-label={sseStatusMeta.label}
              title={
                connection?.online
                  ? `${sseStatusMeta.label} (:${connection.port})`
                  : sseStatusMeta.label
              }
              className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-xl text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            >
              {restartingSidecar ? (
                <RefreshCw className="h-4 w-4 ukb-motion-spin text-[var(--accent)]" aria-hidden="true" />
              ) : (
                <span
                  className={`h-2 w-2 rounded-full ring-3 ${sseStatusMeta.dot} ${sseStatusMeta.ring} ${
                    sseStatusMeta.pulse ? "ukb-motion-pulse" : ""
                  }`}
                />
              )}
            </button>

            <button
              type="button"
              onClick={toggleTheme}
              aria-label={theme === "dark" ? "切换为素纸暖白主题" : "切换为静谧石墨暗色主题"}
              title={theme === "dark" ? "切换为素纸暖白" : "切换为静谧石墨"}
              className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-[8px] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            >
              {theme === "dark" ? (
                <Sun className="h-4 w-4" aria-hidden="true" />
              ) : (
                <Moon className="h-4 w-4" aria-hidden="true" />
              )}
            </button>
          </div>
        </div>
      </div>
    </aside>
  );
};
