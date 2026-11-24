import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ChevronRight,
  ExternalLink,
  Laptop,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Sun,
  X,
} from "lucide-react";
import { apiClient } from "../api/client";
import { pickDirectory, pickImportPaths } from "../api/tauriBridge";
import type { KbSummaryItem, NavSection, ValidationMode } from "../api/types";
import { useAppStore, type ThemeMode } from "../store/useAppStore";
import { ActivityPill } from "./ActivityPill";
import { CommandPalette } from "./CommandPalette";
import { KbSwitcherDropdown } from "./KbSwitcherDropdown";
import { SidebarNav } from "./SidebarNav";
import { WorkspaceDialogs } from "./WorkspaceDialogs";
import { Kbd } from "./ui";

export interface LayoutShellProps {
  kbs: KbSummaryItem[];
  onRefreshKbs: () => void;
  children: React.ReactNode;
}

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
  const [newKbPrefill, setNewKbPrefill] = useState({ name: "", path: "" });
  const [repairOpen, setRepairOpen] = useState(false);
  const [dismissEnvHint, setDismissEnvHint] = useState(false);
  const [restartingSidecar, setRestartingSidecar] = useState(false);

  const kbMenuRef = useRef<HTMLDivElement | null>(null);
  const activityRef = useRef<HTMLDivElement | null>(null);

  const capsule = getTaskCapsule();
  const recentTasks = useMemo(
    () =>
      Object.values(tasksById)
        .sort((a, b) => (b.updated_at || "").localeCompare(a.updated_at || ""))
        .slice(0, 5),
    [tasksById],
  );

  useEffect(() => {
    const sectionName = ALL_NAV_MAP[activeNav];
    document.title = activeKb
      ? `${sectionName} · ${activeKb} | UltraKB`
      : `${sectionName} | UltraKB`;
  }, [activeNav, activeKb]);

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
    const dir = await pickDirectory("打开已有知识库目录或选择新位置");
    if (!dir) return;
    const baseName = dir.split(/[\\/]/).filter(Boolean).pop() ?? "custom-kb";
    setNewKbPrefill({ name: baseName, path: dir });
    setNewKbOpen(true);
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

  const envBannerText = runtimeEnv?.webkitDmabufHint || runtimeEnv?.webview2Hint;
  const fullBleedMain = activeNav === "wiki" || activeNav === "chat" || activeNav === "graph";

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <a
        href="#main-content"
        className="visually-hidden fixed left-3 top-2 z-50 rounded-lg bg-[var(--accent)] px-3 py-1.5 text-xs font-medium text-[var(--accent-ink)] shadow-md"
      >
        跳转到主内容区
      </a>

      {/* Compact Desktop Header Bar */}
      <header className="ukb-glass z-30 flex h-12 shrink-0 items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-3">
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

          <KbSwitcherDropdown
            open={kbMenuOpen}
            onToggle={() => setKbMenuOpen((prev) => !prev)}
            onClose={() => setKbMenuOpen(false)}
            containerRef={kbMenuRef}
            kbs={kbs}
            activeKb={activeKb}
            onSelectKb={setActiveKb}
            onOpenCreateKb={() => {
              setNewKbPrefill({ name: "", path: "" });
              setNewKbOpen(true);
            }}
            onOpenNativeDir={() => void handleOpenNativeDir()}
            onOpenDiagnose={() => setRepairOpen(true)}
          />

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

        <div className="flex items-center gap-2">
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

          <ActivityPill
            open={activityOpen}
            onToggle={() => setActivityOpen((prev) => !prev)}
            onClose={() => setActivityOpen(false)}
            containerRef={activityRef}
            capsule={capsule}
            lastHeartbeatAt={lastHeartbeatAt}
            liveUsage={liveUsage}
            recentTasks={recentTasks}
            activeKb={activeKb}
            onSelectTask={(taskId) => {
              setActiveTaskId(taskId);
              setActiveNav("import");
            }}
            onOpenImportCenter={() => setActiveNav("import")}
          />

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

      {/* Platform Environment Hint Banner (Linux DMA-BUF or Windows missing WebView2) */}
      {envBannerText && !dismissEnvHint && (
        <div className="flex items-center justify-between gap-2 border-b border-[var(--status-warning-border)] bg-[var(--status-warning-soft)] px-4 py-1.5 text-xs text-[var(--status-warning)]">
          <div className="flex flex-wrap items-center gap-2">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{envBannerText}</span>
            {runtimeEnv?.webview2DownloadUrl && (
              <a
                href={runtimeEnv.webview2DownloadUrl}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 font-medium underline"
              >
                下载 WebView2 离线安装包
                <ExternalLink className="h-3 w-3" aria-hidden="true" />
              </a>
            )}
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

      {/* Main Body */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <SidebarNav
          collapsed={sidebarCollapsed}
          activeNav={activeNav}
          onSelectNav={setActiveNav}
          capsule={capsule}
          connection={connection}
          sseState={sseState}
          restartingSidecar={restartingSidecar}
          onRestartSidecar={() => void handleRestartSidecar()}
        />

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

      <CommandPalette
        open={commandPaletteOpen}
        onOpenChange={setCommandPaletteOpen}
        kbs={kbs}
        onQuickImportFiles={() => void handleQuickImportFromPalette(false)}
        onQuickImportFolder={() => void handleQuickImportFromPalette(true)}
        onOpenCreateKb={() => {
          setNewKbPrefill({ name: "", path: "" });
          setNewKbOpen(true);
        }}
        onSwitchValidationMode={(mode) => void handleSwitchValidationMode(mode)}
      />

      <WorkspaceDialogs
        activeKb={activeKb}
        newKbOpen={newKbOpen}
        onNewKbOpenChange={setNewKbOpen}
        initialKbName={newKbPrefill.name}
        initialKbPath={newKbPrefill.path}
        repairOpen={repairOpen}
        onRepairOpenChange={setRepairOpen}
        onRefreshKbs={onRefreshKbs}
      />
    </div>
  );
};
