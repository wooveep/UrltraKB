import React from "react";

export type BadgeTone = "neutral" | "accent" | "repaired" | "warning" | "deferred" | "error";

export interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  tone?: BadgeTone;
  dot?: boolean;
  icon?: React.ReactNode;
}

const TONE_CLASSES: Record<BadgeTone, string> = {
  neutral: "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border-[var(--border-subtle)]",
  accent: "bg-[var(--accent-soft)] text-[var(--accent-text-soft)] border-[var(--accent-border)]/45",
  repaired:
    "bg-[var(--status-repaired-soft)] text-[var(--status-repaired)] border-[var(--status-repaired-border)]/50",
  warning:
    "bg-[var(--status-warning-soft)] text-[var(--status-warning)] border-[var(--status-warning-border)]/50",
  deferred:
    "bg-[var(--status-deferred-soft)] text-[var(--status-deferred)] border-[var(--status-deferred-border)]/50",
  error:
    "bg-[var(--status-error-soft)] text-[var(--status-error)] border-[var(--status-error-border)]/50",
};

const DOT_CLASSES: Record<BadgeTone, string> = {
  neutral: "bg-[var(--text-muted)]",
  accent: "bg-[var(--accent)]",
  repaired: "bg-[var(--status-repaired)]",
  warning: "bg-[var(--status-warning)]",
  deferred: "bg-[var(--status-deferred)]",
  error: "bg-[var(--status-error)]",
};

export const Badge: React.FC<BadgeProps> = ({
  tone = "neutral",
  dot = false,
  icon,
  className = "",
  children,
  ...rest
}) => (
  <span
    className={`inline-flex items-center gap-1.5 rounded-[5px] border px-2 py-0.5 text-xs font-medium leading-tight tabular-nums ${TONE_CLASSES[tone]} ${className}`}
    {...rest}
  >
    {dot && (
      <span
        className={`h-1.5 w-1.5 shrink-0 rounded-full ${DOT_CLASSES[tone]}`}
        aria-hidden="true"
      />
    )}
    {icon}
    {children}
  </span>
);
