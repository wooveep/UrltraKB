import React from "react";
import {
  BookOpen,
  LayoutDashboard,
  MessageSquare,
  Network,
  RefreshCw,
  Settings,
  ShieldCheck,
  Sparkles,
  UploadCloud,
} from "lucide-react";
import type { StreamConnectionState } from "../api/events";
import type { NavSection, SidecarConnection } from "../api/types";
import type { TaskStatusCapsule } from "../store/useAppStore";

interface NavItemDef {
  id: NavSection;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}

const WORKSPACE_NAV: NavItemDef[] = [
  { id: "overview", label: "概览", icon: LayoutDashboard },
  { id: "import", label: "导入中心", icon: UploadCloud },
  { id: "wiki", label: "知识库", icon: BookOpen },
  { id: "chat", label: "问答", icon: MessageSquare },
];

const TOOLS_NAV: NavItemDef[] = [
  { id: "graph", label: "知识图谱", icon: Network },
  { id: "lint", label: "健康检查", icon: ShieldCheck },
  { id: "studio", label: "创作工坊", icon: Sparkles },
];

export interface SidebarNavProps {
  collapsed: boolean;
  activeNav: NavSection;
  onSelectNav: (nav: NavSection) => void;
  capsule: TaskStatusCapsule;
  connection: SidecarConnection | null;
  sseState: StreamConnectionState;
  restartingSidecar: boolean;
  onRestartSidecar: () => void;
}

export const SidebarNav: React.FC<SidebarNavProps> = ({
  collapsed,
  activeNav,
  onSelectNav,
  capsule,
  connection,
  sseState,
  restartingSidecar,
  onRestartSidecar,
}) => {
  const sseStatusMeta =
    sseState === "connected"
      ? { dot: "bg-[var(--status-repaired)]", label: "实时通道已连接", pulse: false }
      : sseState === "reconnecting" || sseState === "connecting"
        ? { dot: "bg-[var(--status-warning)]", label: "正在重连通道", pulse: true }
        : { dot: "bg-[var(--status-error)]", label: "通道离线", pulse: false };

  const renderGroup = (title: string, items: NavItemDef[]) => (
    <div>
      {!collapsed && (
        <div className="mb-1.5 px-2.5 text-[10px] font-semibold tracking-wider text-[var(--text-muted)] uppercase">
          {title}
        </div>
      )}
      <ul className="space-y-0.5">
        {items.map((item) => {
          const Icon = item.icon;
          const active = activeNav === item.id;
          return (
            <li key={item.id}>
              <button
                type="button"
                onClick={() => onSelectNav(item.id)}
                aria-current={active ? "page" : undefined}
                title={collapsed ? item.label : undefined}
                className={`group relative flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium transition-colors ${
                  collapsed ? "justify-center" : ""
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
                {!collapsed && <span className="truncate">{item.label}</span>}
                {!collapsed && item.id === "import" && capsule.deferredPages > 0 && (
                  <span className="ml-auto rounded-full bg-[var(--status-deferred-soft)] px-1.5 py-0.2 text-[10px] font-semibold text-[var(--status-deferred)] tabular-nums">
                    {capsule.deferredPages}
                  </span>
                )}
                {!collapsed &&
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
  );

  return (
    <aside
      aria-label="侧边栏"
      className={`flex shrink-0 flex-col border-r border-[var(--border-subtle)] bg-[var(--bg-surface)]/80 transition-[width] duration-150 ${
        collapsed ? "w-[60px]" : "w-54"
      }`}
    >
      {/* Brand Row */}
      <div
        className={`flex items-center gap-2.5 border-b border-[var(--border-subtle)] px-3 py-3 ${
          collapsed ? "justify-center" : ""
        }`}
      >
        <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-[var(--accent)] text-xs font-bold tracking-tight text-[var(--accent-ink)] shadow-xs">
          U
        </div>
        {!collapsed && (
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
        {renderGroup("工作区", WORKSPACE_NAV)}
        {renderGroup("工具", TOOLS_NAV)}
      </nav>

      {/* Bottom Fixed Settings + Sidecar Connection Indicator */}
      <div className="space-y-2 border-t border-[var(--border-subtle)] p-2">
        <button
          type="button"
          onClick={() => onSelectNav("settings")}
          aria-current={activeNav === "settings" ? "page" : undefined}
          title={collapsed ? "设置" : undefined}
          className={`relative flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium transition-colors ${
            collapsed ? "justify-center" : ""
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
          {!collapsed && <span>设置</span>}
        </button>

        {/* Sidecar Live Status Pill */}
        <div
          className={`rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/70 ${
            collapsed ? "flex justify-center p-1.5" : "p-2.5"
          }`}
        >
          {collapsed ? (
            <button
              type="button"
              onClick={onRestartSidecar}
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
                  onClick={onRestartSidecar}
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
  );
};
