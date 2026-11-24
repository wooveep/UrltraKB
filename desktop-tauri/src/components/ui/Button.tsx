import React from "react";
import { Loader2 } from "lucide-react";

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger" | "subtle";
export type ButtonSize = "xs" | "sm" | "md";

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  icon?: React.ReactNode;
}

const VARIANT_CLASSES: Record<ButtonVariant, string> = {
  primary: "ukb-brand-btn",
  secondary: "ukb-btn-secondary",
  subtle: "ukb-btn-subtle",
  ghost: "ukb-btn-ghost",
  danger: "ukb-btn-danger",
};

const SIZE_CLASSES: Record<ButtonSize, string> = {
  xs: "min-h-7.5 px-2.5 py-1 text-[11px] gap-1.5 rounded-xl",
  sm: "min-h-8.5 px-3.5 py-1.5 text-xs gap-1.5 rounded-xl",
  md: "min-h-10 px-4 py-2 text-xs gap-2 rounded-xl",
};

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  (
    {
      variant = "secondary",
      size = "sm",
      loading = false,
      icon,
      disabled,
      className = "",
      type = "button",
      children,
      ...rest
    },
    ref,
  ) => {
    return (
      <button
        ref={ref}
        type={type}
        disabled={disabled || loading}
        className={`ukb-btn ukb-interactive inline-flex shrink-0 cursor-pointer items-center justify-center font-medium disabled:cursor-not-allowed disabled:opacity-45 ${VARIANT_CLASSES[variant]} ${SIZE_CLASSES[size]} ${className}`}
        {...rest}
      >
        {loading ? <Loader2 className="h-3.5 w-3.5 ukb-motion-spin" aria-hidden="true" /> : icon}
        {children}
      </button>
    );
  },
);

Button.displayName = "Button";
