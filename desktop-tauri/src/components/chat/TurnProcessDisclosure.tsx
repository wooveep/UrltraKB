import React, { useState } from "react";
import { Check, ChevronDown, Loader2, Wrench } from "lucide-react";
import type { ChatTraceStep } from "../../api/types";

export interface TurnProcessDisclosureProps {
  traces: ChatTraceStep[];
  streaming?: boolean;
  durationMs?: number | null;
}

function formatDuration(durationMs: number): string {
  const sec = durationMs / 1000;
  if (sec < 10) return `${sec.toFixed(1)}s`;
  if (sec < 60) return `${Math.round(sec)}s`;
  const mins = Math.floor(sec / 60);
  const rem = Math.round(sec % 60);
  return `${mins}m ${rem}s`;
}

/**
 * DeepSeek-Harness-inspired TurnProcessNodeView:
 * quiet hairline-underlined header row with collapsible retrieval/tool step timeline.
 */
export const TurnProcessDisclosure: React.FC<TurnProcessDisclosureProps> = ({
  traces,
  streaming = false,
  durationMs,
}) => {
  const [open, setOpen] = useState(false);
  const toolTraces = traces.filter((t) => t.kind === "tool");
  if (toolTraces.length === 0) return null;

  const runningCount = toolTraces.filter((t) => t.status === "running").length;
  const isRunning = streaming && runningCount > 0;

  return (
    <div className="mb-3">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        className="group flex w-full cursor-pointer items-center gap-2 border-b border-[var(--border-divider)] pb-2.5 text-left text-[0.8125rem] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
      >
        {isRunning ? (
          <Loader2
            className="ukb-motion-spin h-3.5 w-3.5 shrink-0 text-[var(--accent)]"
            aria-hidden="true"
          />
        ) : (
          <Wrench className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" aria-hidden="true" />
        )}
        <span className="min-w-0 flex-1 truncate tabular-nums">
          思考与检索轨迹 ·{" "}
          {isRunning
            ? `正在检索 (${toolTraces.length} 步)`
            : `已执行 ${toolTraces.length} 步工具检索`}
        </span>
        {durationMs != null && durationMs > 0 && !streaming && (
          <span className="shrink-0 font-mono text-xs font-normal text-[var(--text-muted)] tabular-nums">
            {formatDuration(durationMs)}
          </span>
        )}
        <ChevronDown
          className={`h-3.5 w-3.5 shrink-0 text-[var(--text-muted)] transition-transform duration-150 ${
            open ? "rotate-180" : ""
          }`}
          aria-hidden="true"
        />
      </button>

      {open && (
        <ol className="mt-2.5 space-y-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)]/80 px-3.5 py-3 font-mono text-xs text-[var(--text-secondary)]">
          {toolTraces.map((step, index) => {
            const stepRunning = step.status === "running";
            const stepDone = step.status === "done";
            return (
              <li
                key={step.tool_call_id || `${step.name}-${index}`}
                className="flex items-start gap-2.5"
              >
                <span className="mt-0.5 flex h-4.5 w-4.5 shrink-0 items-center justify-center rounded-full bg-[var(--accent-soft)] text-[0.6875rem] font-medium text-[var(--accent-text-soft)] tabular-nums">
                  {stepRunning ? (
                    <Loader2
                      className="ukb-motion-spin h-3 w-3 text-[var(--accent)]"
                      aria-hidden="true"
                    />
                  ) : stepDone ? (
                    <Check className="h-3 w-3 text-[var(--status-repaired)]" aria-hidden="true" />
                  ) : (
                    index + 1
                  )}
                </span>
                <div className="min-w-0 flex-1 break-all leading-relaxed">
                  <span className="font-semibold text-[var(--text-primary)]">{step.name}</span>
                  {step.arguments ? (
                    <span className="text-[var(--text-muted)]">({step.arguments})</span>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
};
