import React from "react";
import { AlertCircle, AlertTriangle, CheckCircle2, Info, X } from "lucide-react";
import { useAppStore, type ToastTone } from "../../store/useAppStore";

const TONE_STYLES: Record<ToastTone, { accent: string; icon: React.ReactNode }> = {
  info: {
    accent: "ukb-semantic-accent",
    icon: <Info className="h-4 w-4 shrink-0 text-[var(--accent)]" aria-hidden="true" />,
  },
  success: {
    accent: "ukb-semantic-repaired",
    icon: (
      <CheckCircle2
        className="h-4 w-4 shrink-0 text-[var(--status-repaired)]"
        aria-hidden="true"
      />
    ),
  },
  warning: {
    accent: "ukb-semantic-warning",
    icon: (
      <AlertTriangle
        className="h-4 w-4 shrink-0 text-[var(--status-warning)]"
        aria-hidden="true"
      />
    ),
  },
  error: {
    accent: "ukb-semantic-error",
    icon: (
      <AlertCircle className="h-4 w-4 shrink-0 text-[var(--status-error)]" aria-hidden="true" />
    ),
  },
};

/**
 * Centralized Toast notification region respecting accessibility live-region urgency:
 * polite for standard notices, assertive/alert for errors.
 */
export const ToastCenter: React.FC = () => {
  const { toasts, dismissToast } = useAppStore();

  const politeToasts = toasts.filter((t) => t.tone !== "error");
  const alertToasts = toasts.filter((t) => t.tone === "error");

  return (
    <div className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-full max-w-sm flex-col gap-2">
      <div aria-live="polite" aria-atomic="false" className="flex flex-col gap-2">
        {politeToasts.map((toast) => {
          const style = TONE_STYLES[toast.tone];
          return (
            <div
              key={toast.id}
              className={`ukb-semantic-card ukb-frosted ${style.accent} pointer-events-auto flex items-start gap-2.5 rounded-xl px-4 py-3 shadow-[var(--shadow-popover)]`}
            >
              {style.icon}
              <div className="min-w-0 flex-1">
                <div className="text-sm font-semibold text-[var(--text-primary)]">
                  {toast.title}
                </div>
                {toast.description && (
                  <p className="mt-0.5 text-[0.8125rem] leading-normal text-[var(--text-secondary)]">
                    {toast.description}
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => dismissToast(toast.id)}
                aria-label="关闭通知"
                className="inline-flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-lg text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
          );
        })}
      </div>

      <div role="alert" aria-live="assertive" aria-atomic="true" className="flex flex-col gap-2">
        {alertToasts.map((toast) => {
          const style = TONE_STYLES[toast.tone];
          return (
            <div
              key={toast.id}
              className={`ukb-semantic-card ukb-frosted ${style.accent} pointer-events-auto flex items-start gap-2.5 rounded-xl px-4 py-3 shadow-[var(--shadow-popover)]`}
            >
              {style.icon}
              <div className="min-w-0 flex-1">
                <div className="text-sm font-semibold text-[var(--text-primary)]">
                  {toast.title}
                </div>
                {toast.description && (
                  <p className="mt-0.5 text-[0.8125rem] leading-normal text-[var(--text-secondary)]">
                    {toast.description}
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => dismissToast(toast.id)}
                aria-label="关闭错误通知"
                className="inline-flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-lg text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
};
