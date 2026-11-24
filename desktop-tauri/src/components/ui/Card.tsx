import React from "react";

export interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  padding?: "none" | "sm" | "md" | "lg";
  interactive?: boolean;
}

const PAD_MAP = {
  none: "",
  sm: "p-3.5",
  md: "p-4 sm:p-5",
  lg: "p-5 sm:p-6",
};

export const Card: React.FC<CardProps> = ({
  padding = "md",
  interactive = false,
  className = "",
  children,
  ...rest
}) => (
  <div
    className={`ukb-card rounded-xl ${PAD_MAP[padding]} ${
      interactive ? "transition-colors duration-150 hover:border-[var(--border-strong)]" : ""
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
  <div className={`flex flex-wrap items-start justify-between gap-2 ${className}`}>
    <div className="min-w-0">
      <div className="flex items-center gap-2 text-sm font-semibold tracking-tight text-[var(--text-primary)]">
        {icon}
        <span className="truncate">{title}</span>
      </div>
      {subtitle && (
        <p className="mt-0.5 text-xs leading-relaxed text-[var(--text-muted)]">{subtitle}</p>
      )}
    </div>
    {actions && <div className="flex shrink-0 items-center gap-1.5">{actions}</div>}
  </div>
);
