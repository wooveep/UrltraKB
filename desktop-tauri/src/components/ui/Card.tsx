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
    className={`${interactive ? "ukb-card-interactive ukb-surface-transition" : "ukb-card"} rounded-[10px] ${PAD_MAP[padding]} ${className}`}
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
      <div className="flex items-center gap-2 text-base font-semibold tracking-[-0.01em] text-[var(--text-primary)]">
        {icon}
        <span className="truncate">{title}</span>
      </div>
      {subtitle && (
        <p className="mt-1 text-[0.8125rem] font-normal leading-normal text-[var(--text-muted)]">
          {subtitle}
        </p>
      )}
    </div>
    {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
  </div>
);
