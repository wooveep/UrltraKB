import React from "react";

export interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  padding?: "none" | "sm" | "md" | "lg";
  interactive?: boolean;
}

const PAD_MAP = {
  none: "",
  sm: "p-4",
  md: "p-5",
  lg: "p-6",
};

export const Card: React.FC<CardProps> = ({
  padding = "md",
  interactive = false,
  className = "",
  children,
  ...rest
}) => (
  <div
    className={`ukb-card rounded-2xl ${PAD_MAP[padding]} ${
      interactive
        ? "transition-all duration-150 hover:-translate-y-0.5 hover:border-[var(--accent-border)]"
        : ""
    } ${className}`}
    {...rest}
  >
    {children}
  </div>
);

export interface CardHeaderProps {
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  icon?: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
}

export const CardHeader: React.FC<CardHeaderProps> = ({
  title,
  subtitle,
  icon,
  actions,
  className = "",
}) => (
  <div className={`flex flex-wrap items-start justify-between gap-2.5 ${className}`}>
    <div className="min-w-0">
      <div className="flex items-center gap-2 text-sm font-semibold tracking-tight text-[var(--text-primary)]">
        {icon}
        <span className="truncate">{title}</span>
      </div>
      {subtitle && (
        <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">{subtitle}</p>
      )}
    </div>
    {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
  </div>
);
