import React from "react";
import { Activity, ArrowRight, HeartPulse } from "lucide-react";
import type { EventUsage, RuntimeTaskDetail } from "../api/types";
import type { TaskStatusCapsule } from "../store/useAppStore";
import { Badge, Button, getTaskStatusTone } from "./ui";

export interface ActivityPillProps {
  open: boolean;
  onToggle: () => void;
  onClose: () => void;
  containerRef: React.RefObject<HTMLDivElement | null>;
  capsule: TaskStatusCapsule;
  lastHeartbeatAt: number | null;
  liveUsage: EventUsage;
  recentTasks: RuntimeTaskDetail[];
  activeKb: string;
  onSelectTask: (taskId: string) => void;
  onOpenImportCenter: () => void;
}

export const ActivityPill: React.FC<ActivityPillProps> = ({
  open,
  onToggle,
  onClose,
  containerRef,
  capsule,
  lastHeartbeatAt,
  liveUsage,
  recentTasks,
  activeKb,
  onSelectTask,
  onOpenImportCenter,
}) => {
  const activeAlerts = capsule.softWarnings + capsule.deferredPages + capsule.failed;

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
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
        {capsule.autoRepaired > 0 && <Badge tone="repaired">修复 {capsule.autoRepaired}</Badge>}
        {capsule.softWarnings > 0 && <Badge tone="warning">警告 {capsule.softWarnings}</Badge>}
        {capsule.deferredPages > 0 && (
          <Badge tone="deferred">待补页 {capsule.deferredPages}</Badge>
        )}
        {capsule.failed > 0 && <Badge tone="error">失败 {capsule.failed}</Badge>}
      </button>

      {open && (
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
                      onSelectTask(task.task_id);
                      onClose();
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
                    <Badge tone={getTaskStatusTone(task.status)}>{task.status}</Badge>
                  </button>
                ))}
              </div>
            )}

            <Button
              variant="subtle"
              size="xs"
              className="w-full"
              onClick={() => {
                onClose();
                onOpenImportCenter();
              }}
            >
              打开导入中心与诊断检视器
              <ArrowRight className="h-3 w-3" aria-hidden="true" />
            </Button>
          </div>
        </div>
      )}
    </div>
  );
};
