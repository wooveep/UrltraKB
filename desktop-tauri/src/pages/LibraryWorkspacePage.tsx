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
      {/* Architectural Underline Tab Header */}
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-[var(--border-divider)] bg-[var(--bg-canvas)] px-6 pt-2.5">
        <div
          role="tablist"
          aria-label="知识空间子视图"
          className="flex items-center gap-1"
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
                className={`ukb-interactive relative inline-flex cursor-pointer items-center gap-1.5 px-3 pb-3 pt-1.5 text-sm font-medium ${
                  active
                    ? "text-[var(--text-primary)]"
                    : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                }`}
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
                <span>{label}</span>
                {active && (
                  <span
                    aria-hidden="true"
                    className="absolute inset-x-2 bottom-0 h-[2px] rounded-t-full bg-[var(--text-primary)]"
                  />
                )}
              </button>
            );
          })}
        </div>

        {/* Right Quick Actions */}
        <div className="flex flex-wrap items-center gap-2 pb-2">
          <button
            type="button"
            disabled={!activeKb}
            onClick={() => void handleToggleWatch()}
            title={
              watchQuery.data?.active
                ? `正在监听 ${watchQuery.data.raw_dir || "raw/"}，点击停止`
                : "开启 raw/ 目录自动监听"
            }
            className="ukb-btn ukb-btn-secondary ukb-interactive inline-flex min-h-8.5 cursor-pointer items-center gap-1.5 rounded-[8px] px-3 text-[0.8125rem] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-45"
          >
            {watchQuery.data?.active ? (
              <span
                className="h-2 w-2 rounded-full bg-[var(--status-repaired)] ukb-motion-pulse"
                aria-hidden="true"
              />
            ) : (
              <Radar className="h-4 w-4 text-[var(--text-muted)]" aria-hidden="true" />
            )}
            <span>{watchQuery.data?.active ? "目录监听中" : "目录监听"}</span>
          </button>

          <Button
            variant="secondary"
            size="sm"
            icon={<Activity className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
            onClick={() => setTaskDrawerOpen(true)}
          >
            <span>任务抽屉</span>
            {capsule.running > 0 && (
              <span className="rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-xs font-medium text-[var(--accent-text-soft)] tabular-nums">
                {capsule.running}
              </span>
            )}
          </Button>

          <Button
            variant="primary"
            size="sm"
            icon={<UploadCloud className="h-4 w-4" aria-hidden="true" />}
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
