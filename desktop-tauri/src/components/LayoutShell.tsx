import React, { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, ExternalLink, UploadCloud, X } from "lucide-react";
import { apiClient } from "../api/client";
import {
  isTauriRuntime,
  pickDirectory,
  pickImportPaths,
  subscribeNativeDragDrop,
} from "../api/tauriBridge";
import type { KbSummaryItem, NavSection, ValidationMode } from "../api/types";
import { useAppStore } from "../store/useAppStore";
import { inferKbNameFromPath } from "../utils/kbName";
import { CommandPalette } from "./CommandPalette";
import { QuickImportModal } from "./QuickImportModal";
import { SidebarNav } from "./SidebarNav";
import { AboutDialog } from "./AboutDialog";
import { TaskDiagnosticsDrawer } from "./TaskDiagnosticsDrawer";
import { WorkspaceDialogs } from "./WorkspaceDialogs";

export interface LayoutShellProps {
  kbs: KbSummaryItem[];
  kbRoot?: string;
  onRefreshKbs: () => void;
  children: React.ReactNode;
}

const SECTION_TITLES: Record<NavSection, string> = {
  overview: "AI 对话",
  chat: "AI 对话",
  import: "知识空间 · 资料与导入",
  wiki: "知识空间 · Wiki 笔记",
  graph: "知识空间 · 知识图谱",
  lint: "知识空间 · 健康检查",
  studio: "创作工坊",
  settings: "配置中心",
};

export const LayoutShell: React.FC<LayoutShellProps> = ({
  kbs,
  kbRoot,
  onRefreshKbs,
  children,
}) => {
  const {
    sidebarCollapsed,
    toggleSidebar,
    commandPaletteOpen,
    setCommandPaletteOpen,
    taskDrawerOpen,
    setTaskDrawerOpen,
    quickImportOpen,
    setQuickImportOpen,
    kbRepairOpen,
    setKbRepairOpen,
    newKbModalOpen,
    newKbPrefill,
    setNewKbModalOpen,
    openNewKbModal,
    activeNav,
    setActiveNav,
    activeKb,
    kbOpening,
    openKb,
    startNewChat,
    setPreferredValidationMode,
    connection,
    setConnection,
    runtimeEnv,
    sseState,
    upsertTask,
    setActiveTaskId,
    getTaskCapsule,
    pushToast,
  } = useAppStore();

  const [dismissEnvHint, setDismissEnvHint] = useState(false);
  const [aboutOpen, setAboutOpen] = useState(false);
  const [restartingSidecar, setRestartingSidecar] = useState(false);
  const [windowDragActive, setWindowDragActive] = useState(false);
  const [nativeDragCount, setNativeDragCount] = useState(0);
  const dragDepthRef = useRef(0);
  const quickImportOpenRef = useRef(quickImportOpen);
  quickImportOpenRef.current = quickImportOpen;

  const capsule = getTaskCapsule();

  useEffect(() => {
    const title = SECTION_TITLES[activeNav];
    document.title = activeKb ? `${title} · ${activeKb} | UltraKB` : `${title} | UltraKB`;
  }, [activeNav, activeKb]);

  // Global cross-platform desktop shortcuts: Mod+N, Mod+,, Mod+B, Mod+I (Mod+K handled in CommandPalette)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey || e.isComposing) return;
      const key = e.key.toLowerCase();
      if (key === "n") {
        e.preventDefault();
        startNewChat();
      } else if (key === ",") {
        e.preventDefault();
        setActiveNav("settings");
      } else if (key === "b") {
        e.preventDefault();
        toggleSidebar();
      } else if (key === "i") {
        e.preventDefault();
        setQuickImportOpen(true);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [setActiveNav, setQuickImportOpen, startNewChat, toggleSidebar]);

  const handleOpenNativeDir = async () => {
    try {
      const dir = await pickDirectory("打开已有知识库目录或选择新位置");
      if (!dir) {
        openNewKbModal();
        return;
      }
      openNewKbModal({ name: inferKbNameFromPath(dir, "custom-kb"), path: dir });
    } catch (err) {
      pushToast({
        title: "无法调起系统文件夹选择器",
        description:
          err instanceof Error
            ? `${err.message}；您可直接在弹窗中输入本地目录路径。`
            : "您可直接在弹窗中输入本地目录路径。",
        tone: "warning",
      });
      openNewKbModal();
    }
  };

  const submitDroppedOrPickedPaths = useCallback(
    async (paths: string[], recursive: boolean) => {
      const currentKb = useAppStore.getState().activeKb;
      const currentMode = useAppStore.getState().preferredValidationMode;
      if (!currentKb) {
        pushToast({ title: "请先选择或创建知识库", description: "可在首页引导卡或左侧栏指定本地目录", tone: "warning" });
        openNewKbModal();
        return;
      }
      if (!paths.length) return;
      try {
        const res = await apiClient.importLocal({
          kb: currentKb,
          paths,
          recursive,
          validation_mode: currentMode,
        });
        upsertTask(res.task);
        setActiveTaskId(res.task_id);
        setTaskDrawerOpen(true);
        pushToast({
          title: `已零拷贝提交 ${res.submitted_count} 项资料`,
          description: "右侧抽屉正在实时追踪 6 阶段编译进度",
          tone: "success",
        });
      } catch (err) {
        pushToast({
          title: "提交导入失败",
          description: err instanceof Error ? err.message : String(err),
          tone: "error",
        });
      }
    },
    [openNewKbModal, pushToast, setActiveTaskId, setTaskDrawerOpen, upsertTask],
  );

  // Tauri v2 native Webview full-window drag-and-drop (provides real local absolute paths)
  useEffect(() => {
    if (!isTauriRuntime()) return;
    let disposed = false;
    let unlisten: (() => void) | null = null;

    void subscribeNativeDragDrop((ev) => {
      if (disposed) return;
      // When QuickImportModal is open, it owns native drag-drop so files land in pendingPaths.
      if (quickImportOpenRef.current) {
        setWindowDragActive(false);
        setNativeDragCount(0);
        return;
      }

      if (ev.type === "enter") {
        setNativeDragCount(ev.paths.length);
        setWindowDragActive(true);
      } else if (ev.type === "over") {
        setWindowDragActive(true);
      } else if (ev.type === "leave") {
        setWindowDragActive(false);
        setNativeDragCount(0);
      } else if (ev.type === "drop") {
        setWindowDragActive(false);
        setNativeDragCount(0);
        if (ev.paths.length > 0) {
          void submitDroppedOrPickedPaths(ev.paths, true);
        }
      }
    }).then((fn) => {
      if (disposed) fn();
      else unlisten = fn;
    });

    return () => {
      disposed = true;
      unlisten?.();
    };
  }, [submitDroppedOrPickedPaths]);

  const handleQuickImportFromPalette = async (directories: boolean) => {
    const paths = await pickImportPaths(directories);
    if (!paths.length) {
      setQuickImportOpen(true);
      return;
    }
    await submitDroppedOrPickedPaths(paths, directories);
  };

  const handleSwitchValidationMode = async (mode: ValidationMode) => {
    setPreferredValidationMode(mode);
    try {
      await apiClient.updateValidationSettings({
        kb: activeKb || undefined,
        mode,
        allow_partial_publish: mode === "lenient",
      });
      pushToast({
        title:
          mode === "lenient"
            ? "已切换为智能容错模式 (lenient)"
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

  // HTML5 drag-and-drop fallback strictly for browser dev mode (!isTauriRuntime)
  const handleWindowDragEnter = (e: React.DragEvent) => {
    if (isTauriRuntime() || !e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    dragDepthRef.current += 1;
    setWindowDragActive(true);
  };

  const handleWindowDragLeave = (e: React.DragEvent) => {
    if (isTauriRuntime() || !e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
    if (dragDepthRef.current === 0) setWindowDragActive(false);
  };

  const handleWindowDragOver = (e: React.DragEvent) => {
    if (isTauriRuntime() || !e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
  };

  const handleWindowDrop = (e: React.DragEvent) => {
    if (isTauriRuntime() || !e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    dragDepthRef.current = 0;
    setWindowDragActive(false);

    const droppedPaths: string[] = [];
    for (const file of Array.from(e.dataTransfer.files)) {
      const p = (file as File & { path?: string }).path;
      if (p) droppedPaths.push(p);
    }
    if (droppedPaths.length > 0) {
      void submitDroppedOrPickedPaths(droppedPaths, true);
    } else if (e.dataTransfer.files.length > 0) {
      setQuickImportOpen(true);
      pushToast({
        title: "浏览器沙箱模式请使用原生选择器",
        description: "桌面 Tauri 客户端支持拖放零拷贝直导；当前已为您打开快速导入窗口。",
        tone: "info",
      });
    }
  };

  const envBannerText = runtimeEnv?.webkitDmabufHint || runtimeEnv?.webview2Hint;

  return (
    <div
      onDragEnter={handleWindowDragEnter}
      onDragLeave={handleWindowDragLeave}
      onDragOver={handleWindowDragOver}
      onDrop={handleWindowDrop}
      className="ukb-canvas-skylight relative flex h-screen w-screen overflow-hidden text-[var(--text-primary)]"
    >
      <a
        href="#main-content"
        className="visually-hidden fixed left-3 top-2 z-50 rounded-xl bg-[var(--accent)] px-3 py-1.5 text-sm font-medium text-white shadow-md"
      >
        跳转到主内容区
      </a>

      {/* Modern AI Client Left Sidebar */}
      <SidebarNav
        collapsed={sidebarCollapsed}
        onToggleCollapsed={toggleSidebar}
        activeNav={activeNav}
        kbs={kbs}
        activeKb={activeKb}
        onSelectKb={(kb) => {
          const entry = kbs.find((item) => item.name === kb);
          void openKb(kb, entry?.path, entry?.storage_identity);
        }}
        onOpenCreateKb={() => openNewKbModal()}
        onOpenNativeDir={() => void handleOpenNativeDir()}
        onOpenDiagnose={() => setKbRepairOpen(true)}
        onOpenAbout={() => setAboutOpen(true)}
        capsule={capsule}
        connection={connection}
        sseState={sseState}
        restartingSidecar={restartingSidecar}
        onRestartSidecar={() => void handleRestartSidecar()}
      />

      {/* Main Fluid Content Column */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {envBannerText && !dismissEnvHint && (
          <div className="ukb-semantic-card ukb-semantic-warning flex shrink-0 items-center justify-between gap-2 rounded-none border-x-0 border-t-0 px-4 py-2 text-[0.8125rem] text-[var(--text-secondary)]">
            <div className="flex flex-wrap items-center gap-2">
              <AlertTriangle
                className="h-4 w-4 shrink-0 text-[var(--status-warning)]"
                aria-hidden="true"
              />
              <span>{envBannerText}</span>
              {runtimeEnv?.webview2DownloadUrl && (
                <a
                  href={runtimeEnv.webview2DownloadUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 font-medium text-[var(--accent-text-soft)] underline"
                >
                  下载 WebView2 离线安装包
                  <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                </a>
              )}
            </div>
            <button
              type="button"
              onClick={() => setDismissEnvHint(true)}
              className="cursor-pointer rounded-lg p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              aria-label="关闭环境提示"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        )}

        <main
          id="main-content"
          tabIndex={-1}
          className="ukb-cq-workspace relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden outline-none"
        >
          {children}
        </main>
      </div>

      {/* Full-Window Frosted Blue-White Drag & Drop Overlay */}
      {windowDragActive && (
        <div
          aria-live="polite"
          data-testid="window-drag-overlay"
          className="ukb-glass pointer-events-none fixed inset-0 z-50 flex items-center justify-center p-8"
        >
          <div className="ukb-frosted flex max-w-md flex-col items-center rounded-[24px] border border-dashed border-[var(--border-strong)] px-10 py-10 text-center shadow-[var(--shadow-modal)]">
            <div className="ukb-hero-orb flex h-14 w-14 items-center justify-center rounded-2xl">
              <UploadCloud className="h-6 w-6" aria-hidden="true" />
            </div>
            <h2 className="mt-4 text-lg font-semibold tracking-[-0.015em] text-[var(--text-primary)]">
              {nativeDragCount > 0
                ? `松手即零拷贝导入 ${nativeDragCount} 项本地资料`
                : "松手即零拷贝导入资料"}
            </h2>
            <p className="mt-1.5 text-sm leading-relaxed text-[var(--text-secondary)]">
              支持 PDF、Office、Markdown 及整个目录，将自动提交至{" "}
              <strong className="font-semibold text-[var(--accent-text-soft)]">
                {activeKb || "当前知识库"}
              </strong>{" "}
              并在右侧展开 6 阶段编译抽屉。
            </p>
          </div>
        </div>
      )}

      {/* Global Overlays & Drawers */}
      <TaskDiagnosticsDrawer open={taskDrawerOpen} onOpenChange={setTaskDrawerOpen} />

      <QuickImportModal open={quickImportOpen} onOpenChange={setQuickImportOpen} />

      <CommandPalette
        open={commandPaletteOpen}
        onOpenChange={setCommandPaletteOpen}
        kbs={kbs}
        onQuickImportFiles={() => void handleQuickImportFromPalette(false)}
        onQuickImportFolder={() => void handleQuickImportFromPalette(true)}
        onOpenCreateKb={() => openNewKbModal()}
        onSwitchValidationMode={(mode) => void handleSwitchValidationMode(mode)}
      />

      <AboutDialog open={aboutOpen} onOpenChange={setAboutOpen} />

      <WorkspaceDialogs
        activeKb={kbOpening?.status === "failed" ? kbOpening.kb : activeKb}
        failedOpenPath={kbOpening?.status === "failed" ? kbOpening.path : undefined}
        kbRoot={kbRoot}
        newKbOpen={newKbModalOpen}
        onNewKbOpenChange={setNewKbModalOpen}
        initialKbName={newKbPrefill.name}
        initialKbPath={newKbPrefill.path}
        repairOpen={kbRepairOpen}
        onRepairOpenChange={setKbRepairOpen}
        onRefreshKbs={onRefreshKbs}
      />
    </div>
  );
};
