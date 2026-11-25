import React from "react";
import { Check, Copy, FileSearch, RotateCcw } from "lucide-react";
import { Badge } from "../ui";
import type { BadgeTone } from "../ui";

export interface TurnTailActionsProps {
  copied: boolean;
  citationCount: number;
  outcomeLabel?: string | null;
  outcomeTone?: BadgeTone;
  durationMs?: number | null;
  isLatest: boolean;
  canRegenerate: boolean;
  onCopy: () => void;
  onRegenerate: () => void;
  onVerifyCitations: () => void;
}

function formatDurationShort(durationMs: number): string {
  const sec = durationMs / 1000;
  return sec < 10 ? `${sec.toFixed(1)}s` : `${Math.round(sec)}s`;
}

/**
 * DeepSeek-Harness-inspired TurnTailNodeView + MessageIconActions:
 * compact bottom-left icon bar (always visible on the latest turn, hover/focus-revealed on earlier turns).
 */
export const TurnTailActions: React.FC<TurnTailActionsProps> = ({
  copied,
  citationCount,
  outcomeLabel,
  outcomeTone = "neutral",
  durationMs,
  isLatest,
  canRegenerate,
  onCopy,
  onRegenerate,
  onVerifyCitations,
}) => {
  return (
    <div
      className={`mt-3 flex flex-wrap items-center gap-1.5 pt-1 ${
        isLatest ? "opacity-100" : "ukb-hover-actions"
      }`}
    >
      <button
        type="button"
        onClick={onCopy}
        aria-label="复制回答内容"
        title="复制回答内容"
        className="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-lg text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
      >
        {copied ? (
          <Check className="h-3.5 w-3.5 text-[var(--status-repaired)]" aria-hidden="true" />
        ) : (
          <Copy className="h-3.5 w-3.5" aria-hidden="true" />
        )}
      </button>

      {canRegenerate && (
        <button
          type="button"
          onClick={onRegenerate}
          aria-label="重新生成回答"
          title="重新生成回答"
          className="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-lg text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      )}

      <button
        type="button"
        onClick={onVerifyCitations}
        className="ukb-btn ukb-btn-ghost ukb-interactive inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-lg px-2.5 text-xs font-medium text-[var(--text-secondary)] hover:bg-[var(--accent-soft)] hover:text-[var(--accent-text-soft)]"
      >
        <FileSearch className="h-3.5 w-3.5" aria-hidden="true" />
        <span>{citationCount > 0 ? `核对出处 (${citationCount})` : "核对出处"}</span>
      </button>

      {(outcomeLabel || (durationMs != null && durationMs > 0)) && (
        <div className="ml-1 flex items-center gap-2">
          {outcomeLabel && (
            <Badge tone={outcomeTone} dot>
              {outcomeLabel}
            </Badge>
          )}
          {durationMs != null && durationMs > 0 && (
            <span className="font-mono text-xs text-[var(--text-muted)] tabular-nums">
              {formatDurationShort(durationMs)}
            </span>
          )}
        </div>
      )}
    </div>
  );
};
