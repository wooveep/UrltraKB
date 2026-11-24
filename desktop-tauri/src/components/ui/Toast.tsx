import React from "react";
import { AlertCircle, AlertTriangle, CheckCircle2, Info, X } from "lucide-react";
import { useAppStore, type ToastTone } from "../../store/useAppStore";

const TONE_STYLES: Record<ToastTone, { border: string; icon: React.ReactNode }> = {
  info: {
    border: "border-[var(--accent-border)]",
    icon: <Info className="h-4 w-4 shrink-0 text-[var(--accent)]" aria-hidden="true" />,
  },
  success: {
    border: "border-[var(--status-repaired-border)]",
    icon: (
      <CheckCircle2
        className="h-4 w-4 shrink-0 text-[var(--status-repaired)]"
        aria-hidden="true"
      />
    ),
  },
  warning: {
    border: "border-[var(--status-warning-border)]",
    icon: (
      <AlertTriangle
        className="h-4 w-4 shrink-0 text-[var(--status-warning)]"
        aria-hidden="true"
      />
    ),
  },
  error: {
    border: "border-[var(--status-error-border)]",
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
              className={`pointer-events-auto flex items-start gap-2.5 rounded-xl border bg-[var(--bg-surface)] px-3.5 py-3 shadow-[var(--shadow-popover)] ${style.border}`}
            >
              {style.icon}
              <div className="min-w-0 flex-1">
                <div className="text-xs font-semibold text-[var(--text-primary)]">
                  {toast.title}
                </div>
                {toast.description && (
                  <p className="mt-0.5 text-[11px] leading-relaxed text-[var(--text-secondary)]">
                    {toast.description}
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => dismissToast(toast.id)}
                aria-label="关闭通知"
                className="inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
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
              className={`pointer-events-auto flex items-start gap-2.5 rounded-xl border bg-[var(--bg-surface)] px-3.5 py-3 shadow-[var(--shadow-popover)] ${style.border}`}
            >
              {style.icon}
              <div className="min-w-0 flex-1">
                <div className="text-xs font-semibold text-[var(--text-primary)]">
                  {toast.title}
                </div>
                {toast.description && (
                  <p className="mt-0.5 text-[11px] leading-relaxed text-[var(--text-secondary)]">
                    {toast.description}
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => dismissToast(toast.id)}
                aria-label="关闭错误通知"
                className="inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
};
