import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  Database,
  FolderOpen,
  HeartPulse,
  Laptop,
  LayoutDashboard,
  MessageSquare,
  Moon,
  Network,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  RefreshCw,
  Search,
  Settings,
  ShieldCheck,
  Sparkles,
  Sun,
  UploadCloud,
  Wrench,
  X,
} from "lucide-react";
import { apiClient } from "../api/client";
import { pickDirectory, pickImportPaths } from "../api/tauriBridge";
import type {
  KbIntegrityReport,
  KbSummaryItem,
  NavSection,
  ValidationMode,
} from "../api/types";
import { useAppStore, type ThemeMode } from "../store/useAppStore";
import { CommandPalette } from "./CommandPalette";
import { Badge, Button, Kbd, Modal } from "./ui";

export interface LayoutShellProps {
  kbs: KbSummaryItem[];
  onRefreshKbs: () => void;
  children: React.ReactNode;
}

interface NavItemDef {
  id: NavSection;
  label: string;
  shortLabel: string;
  icon: React.ComponentType<{ className?: string }>;
}

const WORKSPACE_NAV: NavItemDef[] = [
  { id: "overview", label: "概览", shortLabel: "概览", icon: LayoutDashboard },
  { id: "import", label: "导入中心", shortLabel: "导入", icon: UploadCloud },
  { id: "wiki", label: "知识库", shortLabel: "Wiki", icon: BookOpen },
  { id: "chat", label: "问答", shortLabel: "问答", icon: MessageSquare },
];

const TOOLS_NAV: NavItemDef[] = [
  { id: "graph", label: "知识图谱", shortLabel: "图谱", icon: Network },
  { id: "lint", label: "健康检查", shortLabel: "检查", icon: ShieldCheck },
  { id: "studio", label: "创作工坊", shortLabel: "工坊", icon: Sparkles },
];

const ALL_NAV_MAP: Record<NavSection, string> = {
  overview: "概览",
  import: "导入中心",
  wiki: "知识库",
  chat: "问答工作台",
  graph: "知识图谱",
  lint: "健康检查",
  studio: "创作工坊",
  settings: "设置",
};

export const LayoutShell: React.FC<LayoutShellProps> = ({ kbs, onRefreshKbs, children }) => {
  const {
    themeMode,
    setThemeMode,
    sidebarCollapsed,
    toggleSidebar,
    commandPaletteOpen,
    setCommandPaletteOpen,
    activeNav,
    setActiveNav,
    activeKb,
    setActiveKb,
    connection,
    setConnection,
    runtimeEnv,
    sseState,
    lastHeartbeatAt,
    liveUsage,
    tasksById,
    upsertTask,
    setActiveTaskId,
    getTaskCapsule,
    pushToast,
  } = useAppStore();

  const [kbMenuOpen, setKbMenuOpen] = useState(false);
  const [activityOpen, setActivityOpen] = useState(false);
  const [newKbOpen, setNewKbOpen] = useState(false);
  const [newKbName, setNewKbName] = useState("");
  const [newKbPath, setNewKbPath] = useState("");
  const [creating, setCreating] = useState(false);
  const [createErr, setCreateErr] = useState<string | null>(null);

  const [repairOpen, setRepairOpen] = useState(false);
  const [diagnosing, setDiagnosing] = useState(false);
  const [repairing, setRepairing] = useState(false);
  const [integrityReport, setIntegrityReport] = useState<KbIntegrityReport | null>(null);
  const [repairNotice, setRepairNotice] = useState<string | null>(null);
  const [dismissEnvHint, setDismissEnvHint] = useState(false);
  const [restartingSidecar, setRestartingSidecar] = useState(false);

  const kbMenuRef = useRef<HTMLDivElement | null>(null);
  const activityRef = useRef<HTMLDivElement | null>(null);

  const capsule = getTaskCapsule();
  const activeKbMeta = useMemo(
    () => kbs.find((item) => item.name === activeKb) ?? null,
    [kbs, activeKb],
  );
  const recentTasks = useMemo(
    () =>
      Object.values(tasksById)
        .sort((a, b) => (b.updated_at || "").localeCompare(a.updated_at || ""))
        .slice(0, 5),
    [tasksById],
  );

  // Update window/document title per accessibility guidelines
  useEffect(() => {
    const sectionName = ALL_NAV_MAP[activeNav];
    document.title = activeKb
      ? `${sectionName} · ${activeKb} | UltraKB`
      : `${sectionName} | UltraKB`;
  }, [activeNav, activeKb]);

  // Dismiss floating dropdowns on outside pointerdown or Escape
  useEffect(() => {
    if (!kbMenuOpen && !activityOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (kbMenuOpen && kbMenuRef.current && target && !kbMenuRef.current.contains(target)) {
        setKbMenuOpen(false);
      }
      if (activityOpen && activityRef.current && target && !activityRef.current.contains(target)) {
        setActivityOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setKbMenuOpen(false);
        setActivityOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [kbMenuOpen, activityOpen]);

  const handleOpenNativeDir = async () => {
    setKbMenuOpen(false);
    const dir = await pickDirectory("打开已有知识库目录或选择新位置");
    if (!dir) return;
    const baseName = dir.split(/[\\/]/).filter(Boolean).pop() ?? "custom-kb";
    setNewKbName(baseName);
    setNewKbPath(dir);
    setNewKbOpen(true);
  };

  const handleCreateKb = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = newKbName.trim();
    if (!trimmed) return;
    setCreating(true);
    setCreateErr(null);
    try {
      await apiClient.initKb({
        kb: trimmed,
        path: newKbPath.trim() ? newKbPath.trim() : null,
      });
      setActiveKb(trimmed);
      onRefreshKbs();
      setNewKbOpen(false);
      setNewKbName("");
      setNewKbPath("");
      pushToast({ title: `知识库 “${trimmed}” 已就绪`, tone: "success" });
    } catch (err) {
      setCreateErr(err instanceof Error ? err.message : "创建知识库失败");
    } finally {
      setCreating(false);
    }
  };

  const handleQuickImportFromPalette = async (directories: boolean) => {
    if (!activeKb) {
      pushToast({ title: "请先选择或新建知识库", tone: "warning" });
      return;
    }
    const paths = await pickImportPaths(directories);
    if (!paths.length) {
      setActiveNav("import");
      return;
    }
    try {
      const res = await apiClient.importLocal({ kb: activeKb, paths, recursive: directories });
      upsertTask(res.task);
      setActiveTaskId(res.task_id);
      setActiveNav("import");
      pushToast({
        title: `已提交导入任务（${res.submitted_count} 项）`,
        description: `任务 ID：${res.task_id}`,
        tone: "success",
      });
    } catch (err) {
      pushToast({
        title: "提交导入失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    }
  };

  const handleSwitchValidationMode = async (mode: ValidationMode) => {
    try {
      await apiClient.updateValidationSettings({
        kb: activeKb || undefined,
        mode,
        allow_partial_publish: mode === "lenient",
      });
      pushToast({
        title:
          mode === "lenient"
            ? "已切换为宽松容错模式 (lenient)"
            : "已切换为严格审计模式 (strict)",
        tone: "success",
      });
    } catch (err) {
      pushToast({
        title: "切换校验模式失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    }
  };

  const handleRunDiagnose = async () => {
    if (!activeKb) return;
    setDiagnosing(true);
    setRepairNotice(null);
    try {
      const report = await apiClient.diagnoseKb(activeKb);
      setIntegrityReport(report);
    } catch (err) {
      setIntegrityReport({
        kb_dir: activeKb,
        healthy: false,
        needs_repair: true,
        db_exists: false,
        wal_exists: false,
        shm_exists: false,
        missing_wal_shm: false,
        recoverable_wal_shm: false,
        symlink_violation: false,
        repair_marker_present: false,
        journals: [],
        pages_count: 0,
        issues: [err instanceof Error ? err.message : "无法连接到诊断接口，请确认 Sidecar 已启动"],
        guidance: ["可尝试执行一键安全恢复或检查数据库文件权限。"],
      });
    } finally {
      setDiagnosing(false);
    }
  };

  const handleRunRepair = async () => {
    if (!activeKb) return;
    setRepairing(true);
    setRepairNotice(null);
    try {
      const res = await apiClient.recoverKb({
        kb: activeKb,
        rebuild_wal_shm: true,
        run_repair: true,
      });
      const summary =
        res.messages.length > 0
          ? res.messages.join("；")
          : res.recovered
            ? "已完成一致性校验与协调文件安全恢复"
            : "恢复未完全通过，请查看诊断详情";
      setRepairNotice(summary);
      await handleRunDiagnose();
      onRefreshKbs();
      pushToast({ title: "KB 一致性恢复已完成", description: summary, tone: "success" });
    } catch (err) {
      setRepairNotice(err instanceof Error ? err.message : "修复失败");
    } finally {
      setRepairing(false);
    }
  };

  const handleRestartSidecar = async () => {
    setRestartingSidecar(true);
    try {
      const next = await apiClient.restartSidecar();
      setConnection(next);
      onRefreshKbs();
      pushToast({
        title: next.online ? `Sidecar 已重连 (:${next.port})` : "Sidecar 仍处于离线状态",
        tone: next.online ? "success" : "warning",
      });
    } finally {
      setRestartingSidecar(false);
    }
  };

  const sseStatusMeta =
    sseState === "connected"
      ? { dot: "bg-[var(--status-repaired)]", label: "实时通道已连接", pulse: false }
      : sseState === "reconnecting" || sseState === "connecting"
        ? { dot: "bg-[var(--status-warning)]", label: "正在重连通道", pulse: true }
        : { dot: "bg-[var(--status-error)]", label: "通道离线", pulse: false };

  const activeAlerts = capsule.softWarnings + capsule.deferredPages + capsule.failed;
  const fullBleedMain = activeNav === "wiki" || activeNav === "chat" || activeNav === "graph";

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      {/* Skip link for keyboard navigation */}
      <a
        href="#main-content"
        className="visually-hidden fixed left-3 top-2 z-50 rounded-lg bg-[var(--accent)] px-3 py-1.5 text-xs font-medium text-[var(--accent-ink)] shadow-md"
      >
        跳转到主内容区
      </a>

      {/* Compact Desktop Header Bar */}
      <header className="ukb-glass z-30 flex h-12 shrink-0 items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-3">
        {/* Left: Sidebar Toggle + Breadcrumb + Workspace Switcher Dropdown */}
        <div className="flex min-w-0 items-center gap-2">
          <button
            type="button"
            onClick={toggleSidebar}
            aria-label={sidebarCollapsed ? "展开左侧导航栏" : "折叠左侧导航栏"}
            aria-expanded={!sidebarCollapsed}
            className="inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg text-[var(--text-secondary)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
          >
            {sidebarCollapsed ? (
              <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
            ) : (
              <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
            )}
          </button>

          {/* KB Workspace Dropdown Card */}
          <div ref={kbMenuRef} className="relative">
            <button
              type="button"
              onClick={() => setKbMenuOpen((prev) => !prev)}
              aria-haspopup="menu"
              aria-expanded={kbMenuOpen}
              aria-label="切换知识库工作区"
              className="inline-flex h-8 max-w-60 cursor-pointer items-center gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 text-xs font-medium text-[var(--text-primary)] transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)]"
            >
              <span className="flex h-4.5 w-4.5 shrink-0 items-center justify-center rounded-md bg-[var(--accent-soft)] text-[var(--accent)]">
                <Database className="h-3 w-3" aria-hidden="true" />
              </span>
              <span className="truncate">{activeKb || "选择知识库"}</span>
              {activeKbMeta && (
                <span className="hidden rounded-full bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-muted)] tabular-nums sm:inline">
                  {activeKbMeta.document_count}
                </span>
              )}
              <ChevronDown
                className={`h-3.5 w-3.5 shrink-0 text-[var(--text-muted)] transition-transform duration-150 ${
                  kbMenuOpen ? "rotate-180" : ""
                }`}
                aria-hidden="true"
              />
            </button>

            {kbMenuOpen && (
              <div
                role="menu"
                aria-label="知识库列表与操作"
                className="absolute left-0 top-10 z-50 w-76 overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] shadow-[var(--shadow-popover)]"
              >
                <div className="border-b border-[var(--border-subtle)] px-3 py-2 text-[11px] font-semibold text-[var(--text-muted)]">
                  知识库工作区 ({kbs.length})
                </div>

                <div className="max-h-60 overflow-y-auto p-1.5">
                  {kbs.length === 0 ? (
                    <div className="px-2.5 py-4 text-center text-xs text-[var(--text-muted)]">
                      暂无本地知识库，请点击下方新建或挂载目录
                    </div>
                  ) : (
                    kbs.map((kb) => {
                      const selected = kb.name === activeKb;
                      return (
                        <button
                          key={kb.name}
                          type="button"
                          role="menuitemradio"
                          aria-checked={selected}
                          onClick={() => {
                            setActiveKb(kb.name);
                            setKbMenuOpen(false);
                          }}
                          className={`flex w-full cursor-pointer items-start gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors ${
                            selected
                              ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                              : "text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                          }`}
                        >
                          <div className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center">
                            {selected ? (
                              <Check className="h-3.5 w-3.5" aria-hidden="true" />
                            ) : (
                              <Database
                                className="h-3.5 w-3.5 text-[var(--text-muted)]"
                                aria-hidden="true"
                              />
                            )}
                          </div>
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center justify-between gap-2">
                              <span className="truncate text-xs font-medium">{kb.name}</span>
                              <span className="shrink-0 font-mono text-[10px] text-[var(--text-muted)] tabular-nums">
                                {kb.document_count} 篇
                              </span>
                            </div>
                            <div className="truncate font-mono text-[10px] text-[var(--text-muted)]">
                              {kb.path}
                            </div>
                          </div>
                        </button>
                      );
                    })
                  )}
                </div>

                <div className="border-t border-[var(--border-subtle)] bg-[var(--bg-elevated)]/55 p-1.5">
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setKbMenuOpen(false);
                      setNewKbOpen(true);
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs text-[var(--text-primary)] transition-colors hover:bg-[var(--bg-hover)]"
                  >
                    <Plus className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                    <span>新建知识库</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => void handleOpenNativeDir()}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs text-[var(--text-primary)] transition-colors hover:bg-[var(--bg-hover)]"
                  >
                    <FolderOpen
                      className="h-3.5 w-3.5 text-[var(--text-muted)]"
                      aria-hidden="true"
                    />
                    <span>从原生目录打开 / 挂载</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    disabled={!activeKb}
                    onClick={() => {
                      setKbMenuOpen(false);
                      setRepairOpen(true);
                      void handleRunDiagnose();
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs text-[var(--status-warning)] transition-colors hover:bg-[var(--status-warning-soft)] disabled:cursor-not-allowed disabled:opacity-45"
                  >
                    <Wrench className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>损坏 KB 无打开诊断与修复</span>
                  </button>
                </div>
              </div>
            )}
          </div>

          {/* Breadcrumb */}
          <nav
            aria-label="当前位置"
            className="hidden items-center gap-1.5 text-xs text-[var(--text-muted)] md:flex"
          >
            <ChevronRight className="h-3.5 w-3.5 opacity-60" aria-hidden="true" />
            <span className="font-medium text-[var(--text-primary)]">
              {ALL_NAV_MAP[activeNav]}
            </span>
          </nav>
        </div>

        {/* Right: Command Palette Trigger, Expandable Activity Capsule, Tri-state Theme Switcher */}
        <div className="flex items-center gap-2">
          {/* ⌘K Command Palette Trigger */}
          <button
            type="button"
            onClick={() => setCommandPaletteOpen(true)}
            aria-label="打开全局命令面板"
            className="inline-flex h-8 cursor-pointer items-center gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 text-xs text-[var(--text-muted)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
          >
            <Search className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="hidden lg:inline">快速跳转或命令...</span>
            <Kbd>⌘K</Kbd>
          </button>

          {/* Expandable Real-time Activity Pill */}
          <div ref={activityRef} className="relative">
            <button
              type="button"
              onClick={() => setActivityOpen((prev) => !prev)}
              aria-expanded={activityOpen}
              aria-haspopup="true"
              data-testid="task-status-capsule"
              className="inline-flex h-8 cursor-pointer items-center gap-2 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 text-xs transition-colors hover:border-[var(--accent-border)]"
            >
              {capsule.running > 0 ? (
                <svg
                  className="h-3.5 w-3.5 ukb-motion-spin text-[var(--accent)]"
                  viewBox="0 0 16 16"
                  fill="none"
                  aria-hidden="true"
                >
                  <circle
                    cx="8"
                    cy="8"
                    r="6"
                    stroke="currentColor"
                    strokeOpacity="0.25"
                    strokeWidth="2"
                  />
                  <path
                    d="M14 8a6 6 0 0 0-6-6"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                  />
                </svg>
              ) : (
                <Activity className="h-3.5 w-3.5 text-[var(--text-muted)]" aria-hidden="true" />
              )}
              <span className="font-medium tabular-nums">
                {capsule.running > 0 ? `运行 ${capsule.running}` : "空闲"}
              </span>
              {capsule.autoRepaired > 0 && (
                <Badge tone="repaired">修复 {capsule.autoRepaired}</Badge>
              )}
              {capsule.softWarnings > 0 && (
                <Badge tone="warning">警告 {capsule.softWarnings}</Badge>
              )}
              {capsule.deferredPages > 0 && (
                <Badge tone="deferred">待补页 {capsule.deferredPages}</Badge>
              )}
              {capsule.failed > 0 && <Badge tone="error">失败 {capsule.failed}</Badge>}
            </button>

            {activityOpen && (
              <div className="absolute right-0 top-10 z-50 w-84 overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] shadow-[var(--shadow-popover)]">
                <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-3.5 py-2.5">
                  <div className="flex items-center gap-2 text-xs font-semibold">
                    <Activity className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                    <span>实时任务活动</span>
                  </div>
                  {activeAlerts > 0 && <Badge tone="warning">{activeAlerts} 项关注</Badge>}
                </div>

                <div className="space-y-3 p-3.5 text-xs">
                  <div className="flex items-center justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 px-2.5 py-2 text-[11px]">
                    <span className="inline-flex items-center gap-1.5 text-[var(--text-secondary)]">
                      <HeartPulse
                        className="h-3.5 w-3.5 text-[var(--status-repaired)]"
                        aria-hidden="true"
                      />
                      心跳：{lastHeartbeatAt ? new Date(lastHeartbeatAt).toLocaleTimeString() : "等待事件"}
                    </span>
                    <span className="font-mono text-[var(--text-muted)] tabular-nums">
                      {(liveUsage.prompt_tokens + liveUsage.completion_tokens).toLocaleString()} tok
                    </span>
                  </div>

                  {recentTasks.length === 0 ? (
                    <p className="py-3 text-center text-xs text-[var(--text-muted)]">
                      当前没有运行中或最近的导入任务
                    </p>
                  ) : (
                    <div className="space-y-1.5">
                      {recentTasks.map((task) => (
                        <button
                          key={task.task_id}
                          type="button"
                          onClick={() => {
                            setActiveTaskId(task.task_id);
                            setActiveNav("import");
                            setActivityOpen(false);
                          }}
                          className="flex w-full cursor-pointer items-center justify-between rounded-lg border border-[var(--border-subtle)] px-2.5 py-2 text-left transition-colors hover:bg-[var(--bg-hover)]"
                        >
                          <div className="min-w-0">
                            <div className="truncate font-mono text-[11px] font-medium">
                              {task.task_id}
                            </div>
                            <div className="text-[10px] text-[var(--text-muted)] tabular-nums">
                              {task.kb || activeKb} · {task.units.length} 篇文档
                            </div>
                          </div>
                          <Badge
                            tone={
                              task.status === "running"
                                ? "accent"
                                : task.status === "failed"
                                  ? "error"
                                  : task.status === "partial"
                                    ? "deferred"
                                    : "repaired"
                            }
                          >
                            {task.status}
                          </Badge>
                        </button>
                      ))}
                    </div>
                  )}

                  <Button
                    variant="subtle"
                    size="xs"
                    className="w-full"
                    onClick={() => {
                      setActivityOpen(false);
                      setActiveNav("import");
                    }}
                  >
                    打开导入中心与诊断检视器
                    <ArrowRight className="h-3 w-3" aria-hidden="true" />
                  </Button>
                </div>
              </div>
            )}
          </div>

          {/* Tri-state Theme Switcher (Light / System / Dark) */}
          <div
            role="group"
            aria-label="外观主题切换"
            className="inline-flex h-8 items-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-0.5"
          >
            {(
              [
                { mode: "light" as ThemeMode, label: "浅色主题", icon: Sun },
                { mode: "system" as ThemeMode, label: "跟随系统主题", icon: Laptop },
                { mode: "dark" as ThemeMode, label: "深色主题", icon: Moon },
              ] as const
            ).map(({ mode, label, icon: Icon }) => {
              const active = themeMode === mode;
              return (
                <button
                  key={mode}
                  type="button"
                  onClick={() => setThemeMode(mode)}
                  aria-label={label}
                  aria-pressed={active}
                  title={label}
                  className={`inline-flex h-6.5 w-7 cursor-pointer items-center justify-center rounded-md transition-colors ${
                    active
                      ? "bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-2xs"
                      : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              );
            })}
          </div>
        </div>
      </header>

      {/* Linux WebKitGTK DMA-BUF Hint Banner */}
      {runtimeEnv?.webkitDmabufHint && !dismissEnvHint && (
        <div className="flex items-center justify-between gap-2 border-b border-[var(--status-warning-border)] bg-[var(--status-warning-soft)] px-4 py-1.5 text-xs text-[var(--status-warning)]">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{runtimeEnv.webkitDmabufHint}</span>
          </div>
          <button
            type="button"
            onClick={() => setDismissEnvHint(true)}
            className="cursor-pointer rounded p-1 hover:bg-black/10"
            aria-label="关闭环境提示"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      )}

      {/* Main Body: Collapsible Sidebar + Workspace Canvas */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <aside
          aria-label="侧边栏"
          className={`flex shrink-0 flex-col border-r border-[var(--border-subtle)] bg-[var(--bg-surface)]/80 transition-[width] duration-150 ${
            sidebarCollapsed ? "w-[60px]" : "w-54"
          }`}
        >
          {/* Brand Row */}
          <div
            className={`flex items-center gap-2.5 border-b border-[var(--border-subtle)] px-3 py-3 ${
              sidebarCollapsed ? "justify-center" : ""
            }`}
          >
            <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-[var(--accent)] text-xs font-bold tracking-tight text-[var(--accent-ink)] shadow-xs">
              U
            </div>
            {!sidebarCollapsed && (
              <div className="min-w-0 leading-tight">
                <div className="flex items-center gap-1.5">
                  <span className="text-[13px] font-bold tracking-tight text-[var(--text-primary)]">
                    UltraKB
                  </span>
                  <span className="rounded bg-[var(--accent-soft)] px-1 py-0.2 font-mono text-[9px] font-semibold text-[var(--accent)]">
                    2.0
                  </span>
                </div>
                <div className="truncate text-[10px] text-[var(--text-muted)]">
                  Knowledge Workbench
                </div>
              </div>
            )}
          </div>

          {/* Primary Grouped Navigation */}
          <nav aria-label="主工作区导航" className="flex-1 space-y-4 overflow-y-auto px-2 py-3">
            {/* Group: 工作区 */}
            <div>
              {!sidebarCollapsed && (
                <div className="mb-1.5 px-2.5 text-[10px] font-semibold tracking-wider text-[var(--text-muted)] uppercase">
                  工作区
                </div>
              )}
              <ul className="space-y-0.5">
                {WORKSPACE_NAV.map((item) => {
                  const Icon = item.icon;
                  const active = activeNav === item.id;
                  return (
                    <li key={item.id}>
                      <button
                        type="button"
                        onClick={() => setActiveNav(item.id)}
                        aria-current={active ? "page" : undefined}
                        title={sidebarCollapsed ? item.label : undefined}
                        className={`group relative flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium transition-colors ${
                          sidebarCollapsed ? "justify-center" : ""
                        } ${
                          active
                            ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                            : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                        }`}
                      >
                        {active && (
                          <span
                            aria-hidden="true"
                            className="absolute left-0 top-1.5 bottom-1.5 w-0.5 rounded-full bg-[var(--accent)]"
                          />
                        )}
                        <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                        {!sidebarCollapsed && <span className="truncate">{item.label}</span>}
                        {!sidebarCollapsed && item.id === "import" && capsule.deferredPages > 0 && (
                          <span className="ml-auto rounded-full bg-[var(--status-deferred-soft)] px-1.5 py-0.2 text-[10px] font-semibold text-[var(--status-deferred)] tabular-nums">
                            {capsule.deferredPages}
                          </span>
                        )}
                        {!sidebarCollapsed &&
                          item.id === "import" &&
                          capsule.running > 0 &&
                          capsule.deferredPages === 0 && (
                            <span
                              className="ml-auto h-2 w-2 rounded-full bg-[var(--accent)] ukb-motion-pulse"
                              aria-hidden="true"
                            />
                          )}
                      </button>
                    </li>
                  );
                })}
              </ul>
            </div>

            {/* Group: 工具 */}
            <div>
              {!sidebarCollapsed && (
                <div className="mb-1.5 px-2.5 text-[10px] font-semibold tracking-wider text-[var(--text-muted)] uppercase">
                  工具
                </div>
              )}
              <ul className="space-y-0.5">
                {TOOLS_NAV.map((item) => {
                  const Icon = item.icon;
                  const active = activeNav === item.id;
                  return (
                    <li key={item.id}>
                      <button
                        type="button"
                        onClick={() => setActiveNav(item.id)}
                        aria-current={active ? "page" : undefined}
                        title={sidebarCollapsed ? item.label : undefined}
                        className={`group relative flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium transition-colors ${
                          sidebarCollapsed ? "justify-center" : ""
                        } ${
                          active
                            ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                            : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                        }`}
                      >
                        {active && (
                          <span
                            aria-hidden="true"
                            className="absolute left-0 top-1.5 bottom-1.5 w-0.5 rounded-full bg-[var(--accent)]"
                          />
                        )}
                        <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                        {!sidebarCollapsed && <span className="truncate">{item.label}</span>}
                      </button>
                    </li>
                  );
                })}
              </ul>
            </div>
          </nav>

          {/* Bottom Fixed Settings + Sidecar Connection Indicator */}
          <div className="space-y-2 border-t border-[var(--border-subtle)] p-2">
            <button
              type="button"
              onClick={() => setActiveNav("settings")}
              aria-current={activeNav === "settings" ? "page" : undefined}
              title={sidebarCollapsed ? "设置" : undefined}
              className={`relative flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium transition-colors ${
                sidebarCollapsed ? "justify-center" : ""
              } ${
                activeNav === "settings"
                  ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                  : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              }`}
            >
              {activeNav === "settings" && (
                <span
                  aria-hidden="true"
                  className="absolute left-0 top-1.5 bottom-1.5 w-0.5 rounded-full bg-[var(--accent)]"
                />
              )}
              <Settings className="h-4 w-4 shrink-0" aria-hidden="true" />
              {!sidebarCollapsed && <span>设置</span>}
            </button>

            {/* Sidecar Live Status Pill */}
            <div
              className={`rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/70 ${
                sidebarCollapsed ? "flex justify-center p-1.5" : "p-2.5"
              }`}
            >
              {sidebarCollapsed ? (
                <button
                  type="button"
                  onClick={() => void handleRestartSidecar()}
                  aria-label="检查或重启本地 Sidecar 连接"
                  title={
                    connection?.online
                      ? `Sidecar 已连接 :${connection.port} · ${sseStatusMeta.label}`
                      : "Sidecar 离线，点击重试"
                  }
                  className="relative inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-md hover:bg-[var(--bg-hover)]"
                >
                  <span
                    className={`h-2.5 w-2.5 rounded-full ${sseStatusMeta.dot} ${
                      sseStatusMeta.pulse ? "ukb-motion-pulse" : ""
                    }`}
                  />
                </button>
              ) : (
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between gap-1.5">
                    <div className="flex min-w-0 items-center gap-1.5">
                      <span
                        className={`h-2 w-2 shrink-0 rounded-full ${sseStatusMeta.dot} ${
                          sseStatusMeta.pulse ? "ukb-motion-pulse" : ""
                        }`}
                        aria-hidden="true"
                      />
                      <span className="truncate text-[11px] font-semibold text-[var(--text-primary)]">
                        {connection?.online ? "Sidecar 在线" : "Sidecar 离线"}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={() => void handleRestartSidecar()}
                      aria-label="重连或重启 Sidecar"
                      title="重新连接或重启本地 Sidecar"
                      className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-md text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                    >
                      <RefreshCw
                        className={`h-3 w-3 ${restartingSidecar ? "ukb-motion-spin" : ""}`}
                        aria-hidden="true"
                      />
                    </button>
                  </div>
                  <div className="flex items-center justify-between font-mono text-[10px] text-[var(--text-muted)] tabular-nums">
                    <span>{connection?.online ? `:${connection.port}` : "offline"}</span>
                    <span>
                      {connection?.version
                        ? /^\d/.test(connection.version)
                          ? `v${connection.version}`
                          : connection.version
                        : sseStatusMeta.label}
                    </span>
                  </div>
                </div>
              )}
            </div>
          </div>
        </aside>

        {/* Main Content Area with Container Query Wrapper */}
        <main
          id="main-content"
          tabIndex={-1}
          className={`ukb-cq-workspace min-w-0 flex-1 overflow-auto outline-none ${
            fullBleedMain ? "p-3.5" : "p-5 lg:p-6"
          }`}
        >
          {children}
        </main>
      </div>

      {/* Global Command Palette (⌘K / Ctrl+K) */}
      <CommandPalette
        open={commandPaletteOpen}
        onOpenChange={setCommandPaletteOpen}
        kbs={kbs}
        onQuickImportFiles={() => void handleQuickImportFromPalette(false)}
        onQuickImportFolder={() => void handleQuickImportFromPalette(true)}
        onOpenCreateKb={() => setNewKbOpen(true)}
        onSwitchValidationMode={(mode) => void handleSwitchValidationMode(mode)}
      />

      {/* Create / Mount KB Modal */}
      <Modal
        open={newKbOpen}
        onOpenChange={setNewKbOpen}
        title="新建或挂载本地知识库"
        description="在默认根目录初始化新知识库，或指定任意本机绝对路径直接挂载。"
        size="sm"
      >
        <form onSubmit={(e) => void handleCreateKb(e)} className="space-y-4">
          <div>
            <label htmlFor="ukb-new-kb-name" className="mb-1.5 block text-xs font-medium">
              知识库名称
            </label>
            <input
              id="ukb-new-kb-name"
              type="text"
              required
              autoFocus
              value={newKbName}
              onChange={(e) => setNewKbName(e.target.value)}
              placeholder="例如：research-notes"
              className="w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 py-2 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
          </div>
          <div>
            <label htmlFor="ukb-new-kb-path" className="mb-1.5 block text-xs font-medium">
              自定义绝对目录（可选）
            </label>
            <div className="flex gap-2">
              <input
                id="ukb-new-kb-path"
                type="text"
                value={newKbPath}
                onChange={(e) => setNewKbPath(e.target.value)}
                placeholder="留空则使用默认 kb_root"
                className="flex-1 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 py-2 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
              />
              <Button
                variant="secondary"
                size="sm"
                onClick={async () => {
                  const d = await pickDirectory("选择知识库目录");
                  if (d) setNewKbPath(d);
                }}
              >
                浏览
              </Button>
            </div>
          </div>

          {createErr && (
            <div
              role="alert"
              className="rounded-lg border border-[var(--status-error-border)] bg-[var(--status-error-soft)] px-3 py-2 text-xs text-[var(--status-error)]"
            >
              {createErr}
            </div>
          )}

          <div className="flex justify-end gap-2 pt-1">
            <Button variant="ghost" size="sm" onClick={() => setNewKbOpen(false)}>
              取消
            </Button>
            <Button type="submit" variant="primary" size="sm" loading={creating}>
              {creating ? "创建中..." : "创建并切换"}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Corrupted KB Diagnosis & Recovery Modal */}
      <Modal
        open={repairOpen}
        onOpenChange={setRepairOpen}
        title={`知识库无打开诊断与安全恢复 · ${activeKb}`}
        description="检测网盘同步或异常断电导致的 SQLite -wal/-shm 协调文件缺失及残留修复标记，支持无损一致性恢复。"
        size="md"
      >
        <div className="space-y-4">
          {diagnosing ? (
            <div className="py-8 text-center text-xs text-[var(--text-muted)]">
              正在执行 SQLite 完整性检查...
            </div>
          ) : integrityReport ? (
            <div className="space-y-2.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 p-3.5 text-xs">
              <div className="flex items-center justify-between">
                <span className="font-medium text-[var(--text-secondary)]">健康状态</span>
                <Badge tone={integrityReport.healthy ? "repaired" : "warning"} dot>
                  {integrityReport.healthy ? "健康正常" : "需要关注"}
                </Badge>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[var(--text-muted)]">缺失 -wal/-shm 协调文件</span>
                <span className="font-medium">
                  {integrityReport.missing_wal_shm
                    ? integrityReport.recoverable_wal_shm
                      ? "是（可安全重建）"
                      : "是（主库校验未通过）"
                    : "否"}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[var(--text-muted)]">存在历史 needs-repair.json</span>
                <span className="font-medium">
                  {integrityReport.repair_marker_present ? "是" : "否"}
                </span>
              </div>
              {integrityReport.issues.length > 0 && (
                <ul className="list-disc space-y-1 border-t border-[var(--border-subtle)] pt-2 pl-4 text-[var(--status-warning)]">
                  {integrityReport.issues.map((issue, idx) => (
                    <li key={idx}>{issue}</li>
                  ))}
                </ul>
              )}
              {integrityReport.guidance.length > 0 && (
                <p className="text-[11px] leading-relaxed text-[var(--text-secondary)]">
                  建议：{integrityReport.guidance.join(" ")}
                </p>
              )}
            </div>
          ) : null}

          {repairNotice && (
            <div className="rounded-lg border border-[var(--accent-border)] bg-[var(--accent-soft)] p-3 text-xs text-[var(--accent)]">
              {repairNotice}
            </div>
          )}

          <div className="flex justify-end gap-2">
            <Button
              variant="secondary"
              size="sm"
              loading={diagnosing}
              onClick={() => void handleRunDiagnose()}
            >
              重新诊断
            </Button>
            <Button
              variant="primary"
              size="sm"
              loading={repairing}
              onClick={() => void handleRunRepair()}
            >
              {repairing ? "恢复中..." : "一键安全恢复"}
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setRepairOpen(false)}>
              关闭
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
};
