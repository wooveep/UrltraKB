import React from "react";

export interface KbdProps extends React.HTMLAttributes<HTMLElement> {
  children: React.ReactNode;
}

export const Kbd: React.FC<KbdProps> = ({ className = "", children, ...rest }) => (
  <kbd
    className={`inline-flex min-w-5 items-center justify-center rounded-md border border-[var(--border-strong)] bg-[var(--bg-elevated)] px-1.5 py-0.5 font-mono text-[10px] font-medium leading-none text-[var(--text-secondary)] shadow-[0_1px_0_var(--border-subtle)] ${className}`}
    {...rest}
  >
    {children}
  </kbd>
);
