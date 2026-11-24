import React from "react";

export interface EmptyStateProps {
  icon?: React.ReactNode;
  title: string;
  description?: string;
  action?: React.ReactNode;
  compact?: boolean;
  className?: string;
}

export const EmptyState: React.FC<EmptyStateProps> = ({
  icon,
  title,
  description,
  action,
  compact = false,
  className = "",
}) => (
  <div
    className={`flex flex-col items-center justify-center rounded-2xl border border-dashed border-[var(--border-strong)] bg-[var(--bg-elevated)]/45 text-center ${
      compact ? "px-6 py-9" : "px-8 py-14"
    } ${className}`}
  >
    {icon && (
      <div className="mb-3.5 flex h-12 w-12 items-center justify-center rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--accent)] shadow-[var(--shadow-card)]">
        {icon}
      </div>
    )}
    <h3 className="text-base font-semibold tracking-[-0.01em] text-[var(--text-primary)]">
      {title}
    </h3>
    {description && (
      <p className="mt-1.5 max-w-md text-[0.8125rem] leading-normal text-[var(--text-muted)]">
        {description}
      </p>
    )}
    {action && (
      <div className="mt-5 flex flex-wrap items-center justify-center gap-2.5">{action}</div>
    )}
  </div>
);
