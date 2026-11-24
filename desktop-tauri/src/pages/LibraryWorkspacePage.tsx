import React from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  BookOpen,
  FileStack,
  Network,
  Radar,
  ShieldCheck,
  UploadCloud,
} from "lucide-react";
import { apiClient } from "../api/client";
import { Button } from "../components/ui";
import { useAppStore, type LibraryTab } from "../store/useAppStore";
import { GraphPage } from "./GraphPage";
import { LibrarySourcesView } from "./LibrarySourcesView";
import { LintPage } from "./LintPage";
import { WikiPage } from "./WikiPage";

const LIBRARY_TABS: Array<{
  id: LibraryTab;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}> = [
  { id: "import", label: "资料与导入", icon: FileStack },
  { id: "wiki", label: "Wiki 笔记", icon: BookOpen },
  { id: "graph", label: "知识图谱", icon: Network },
  { id: "lint", label: "健康检查", icon: ShieldCheck },
];

export const LibraryWorkspacePage: React.FC = () => {
  const {
    activeNav,
    activeKb,
    openLibrarySpace,
    setQuickImportOpen,
    setTaskDrawerOpen,
    getTaskCapsule,
    pushToast,
  } = useAppStore();

  const currentTab: LibraryTab =
    activeNav === "wiki" || activeNav === "graph" || activeNav === "lint" ? activeNav : "import";

  const capsule = getTaskCapsule();

  const watchQuery = useQuery({
    queryKey: ["watch-status", activeKb],
    queryFn: () => apiClient.getWatchStatus(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const handleToggleWatch = async () => {
    if (!activeKb) return;
    try {
      if (watchQuery.data?.active) {
        await apiClient.stopWatch(activeKb);
        pushToast({ title: "已停止目录自动监听", tone: "info" });
      } else {
        await apiClient.startWatch(activeKb);
        pushToast({ title: "已开启 raw/ 目录自动监听", tone: "success" });
      }
      void watchQuery.refetch();
    } catch (err) {
      pushToast({
        title: "切换监听状态失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    }
  };

  const fullBleed = currentTab === "wiki" || currentTab === "graph";

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden">
      {/* Top Clean Blue-White Segmented Pill Header */}
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)]/80 bg-[var(--bg-canvas)]/85 px-5 py-3">
        <div
          role="tablist"
          aria-label="知识空间子视图"
          className="inline-flex items-center rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-1 shadow-2xs"
        >
          {LIBRARY_TABS.map(({ id, label, icon: Icon }) => {
            const active = currentTab === id;
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => openLibrarySpace(id)}
                className={`inline-flex cursor-pointer items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium transition-all ${
                  active
                    ? "bg-[var(--accent-soft)] font-semibold text-[var(--accent-text-soft)] shadow-2xs"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                }`}
              >
                <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{label}</span>
              </button>
            );
          })}
        </div>

        {/* Right Quick Actions */}
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={!activeKb}
            onClick={() => void handleToggleWatch()}
            title={
              watchQuery.data?.active
                ? `正在监听 ${watchQuery.data.raw_dir || "raw/"}，点击停止`
                : "开启 raw/ 目录自动监听"
            }
            className={`inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-full border px-3 text-[11px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${
              watchQuery.data?.active
                ? "border-[var(--status-repaired-border)] bg-[var(--status-repaired-soft)] text-[var(--status-repaired)]"
                : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:border-[var(--accent-border)] hover:text-[var(--text-primary)]"
            }`}
          >
            <Radar
              className={`h-3.5 w-3.5 ${watchQuery.data?.active ? "ukb-motion-pulse" : ""}`}
              aria-hidden="true"
            />
            <span>{watchQuery.data?.active ? "目录监听中" : "目录监听"}</span>
          </button>

          <Button
            variant="secondary"
            size="xs"
            icon={<Activity className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />}
            onClick={() => setTaskDrawerOpen(true)}
          >
            <span>任务抽屉</span>
            {capsule.running > 0 && (
              <span className="rounded-full bg-[var(--accent)] px-1.5 py-0.2 text-[10px] text-white tabular-nums">
                {capsule.running}
              </span>
            )}
          </Button>

          <Button
            variant="primary"
            size="xs"
            icon={<UploadCloud className="h-3.5 w-3.5" aria-hidden="true" />}
            onClick={() => setQuickImportOpen(true)}
          >
            导入资料
          </Button>
        </div>
      </header>

      {/* Active Sub-View */}
      <div className={`min-h-0 flex-1 ${fullBleed ? "overflow-hidden p-4" : "overflow-y-auto p-6"}`}>
        {currentTab === "import" && <LibrarySourcesView />}
        {currentTab === "wiki" && <WikiPage />}
        {currentTab === "graph" && <GraphPage />}
        {currentTab === "lint" && <LintPage />}
      </div>
    </div>
  );
};
