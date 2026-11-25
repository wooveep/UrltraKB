import React, { useEffect, useState } from "react";
import { AlertTriangle, Loader2 } from "lucide-react";

const STAGE_LABELS: Record<string, string> = {
  connecting: "正在连接本地知识库引擎",
  preparing: "正在准备会话与知识上下文",
  context_preparation: "已加载上下文，正在规划检索策略",
  answering: "正在检索知识库并推理生成回答",
  tool: "正在检索知识库原文与 Wiki",
  saving: "正在校验引用并保存会话记录",
};

export function formatElapsedSeconds(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  if (s < 60) return `${s}s`;
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  return `${mins}m ${String(rem).padStart(2, "0")}s`;
}

export interface RunningStatusBarProps {
  stage: string;
  activeToolName?: string | null;
  startedAt: number;
  lastActivityAt: number;
  onOpenSettings?: () => void;
}

/**
 * DeepSeek-Harness-inspired live turn status strip:
 * hairline divider + animated indicator + shimmering stage text + live tabular-nums elapsed clock
 * + quiet stall diagnostic hint if no SSE frame arrives for >= 25 seconds.
 */
export const RunningStatusBar: React.FC<RunningStatusBarProps> = ({
  stage,
  activeToolName,
  startedAt,
  lastActivityAt,
  onOpenSettings,
}) => {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const elapsedSec = Math.max(0, Math.floor((now - startedAt) / 1000));
  const idleSec = Math.max(0, Math.floor((now - lastActivityAt) / 1000));
  const stageText = activeToolName
    ? `正在调用工具：${activeToolName}`
    : STAGE_LABELS[stage] || "正在处理请求";
  const isStalled = idleSec >= 25;

  return (
    <div
      data-testid="chat-running-status"
      aria-live="polite"
      className="mt-3 space-y-2 border-t border-[var(--border-divider)] pt-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 text-[0.8125rem]">
        <div className="flex min-w-0 items-center gap-2">
          <Loader2
            className="ukb-motion-spin h-3.5 w-3.5 shrink-0 text-[var(--accent)]"
            aria-hidden="true"
          />
          <span className="ukb-shimmer-text truncate font-medium">{stageText}</span>
        </div>
        <span className="shrink-0 font-mono text-xs text-[var(--text-muted)] tabular-nums">
          已用时 {formatElapsedSeconds(elapsedSec)}
        </span>
      </div>

      {isStalled && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/80 px-3 py-2 text-xs text-[var(--text-secondary)]">
          <span className="flex items-center gap-1.5">
            <AlertTriangle
              className="h-3.5 w-3.5 shrink-0 text-[var(--status-warning)]"
              aria-hidden="true"
            />
            <span>
              等待上游响应已持续 <strong className="tabular-nums">{idleSec}s</strong>
              ，可随时点击下方「停止」中断，或检查模型接口连通性。
            </span>
          </span>
          {onOpenSettings && (
            <button
              type="button"
              onClick={onOpenSettings}
              className="cursor-pointer font-medium text-[var(--accent)] hover:underline"
            >
              检查模型配置
            </button>
          )}
        </div>
      )}
    </div>
  );
};
