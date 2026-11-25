import React from "react";
import { RefreshCw, SlidersHorizontal, Wrench } from "lucide-react";
import type { FriendlyErrorInfo, RecoveryActionKind } from "../../utils/friendlyErrors";
import { Button } from "../ui";

export interface TurnErrorRowProps {
  error: FriendlyErrorInfo;
  recovering?: boolean;
  onAction: (action: RecoveryActionKind) => void;
  testId?: string;
}

/**
 * DeepSeek-Harness-inspired inline TurnErrorRow:
 * compact 3-column inline failure strip anchored directly inside the failed turn,
 * showing root-cause diagnostics and a 1-click recovery action.
 */
export const TurnErrorRow: React.FC<TurnErrorRowProps> = ({
  error,
  recovering = false,
  onAction,
  testId = "chat-error-banner",
}) => {
  const showRawDetail = Boolean(
    error.rawDetail && error.rawDetail.trim() && error.rawDetail.trim() !== error.description.trim(),
  );

  const renderActionIcon = () => {
    if (error.action === "repair_kb") {
      return <Wrench className="h-3.5 w-3.5" aria-hidden="true" />;
    }
    if (error.action === "open_settings") {
      return <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />;
    }
    if (error.action === "retry" || error.action === "restart_sidecar") {
      return <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />;
    }
    return undefined;
  };

  return (
    <div
      role="alert"
      data-testid={testId}
      className="ukb-semantic-card ukb-semantic-error mt-2 flex flex-wrap items-start justify-between gap-3 rounded-2xl px-4 py-3.5 text-sm"
    >
      <div className="flex min-w-0 flex-1 items-start gap-2.5">
        <span
          className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-[var(--status-error)]"
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-[var(--text-primary)]">{error.title}</span>
            {error.code && (
              <span className="rounded-md bg-[var(--bg-elevated)] px-1.5 py-0.5 font-mono text-[0.6875rem] font-medium text-[var(--text-muted)]">
                {error.code}
              </span>
            )}
          </div>
          <p className="text-[0.8125rem] leading-relaxed text-[var(--text-secondary)]">
            {error.description}
          </p>
          {showRawDetail && (
            <p className="break-all rounded-lg bg-[var(--bg-elevated)]/80 px-2.5 py-1.5 font-mono text-xs leading-relaxed text-[var(--text-muted)]">
              {error.rawDetail}
            </p>
          )}
        </div>
      </div>

      {error.action && error.actionLabel && (
        <div className="shrink-0">
          <Button
            variant={error.action === "repair_kb" ? "primary" : "secondary"}
            size="xs"
            loading={recovering}
            icon={renderActionIcon()}
            onClick={() => onAction(error.action!)}
          >
            {error.actionLabel}
          </Button>
        </div>
      )}
    </div>
  );
};
