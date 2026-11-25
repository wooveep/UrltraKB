import React, { useState } from "react";
import { Eye, EyeOff, X } from "lucide-react";

export interface ApiKeyInputProps {
  id?: string;
  value: string;
  onChange: (value: string) => void;
  savedMasked?: string | null;
  onClearSaved?: () => void;
  placeholder?: string;
  ariaLabel?: string;
  disabled?: boolean;
  required?: boolean;
  autoFocus?: boolean;
}

/**
 * Write-only API key field inspired by DeepSeek Harness:
 * - Unsaved input can be toggled visible/hidden with the eye button.
 * - Saved keys show a non-copyable server-redacted mask (`sk-••••80c`) and support
 *   one-keystroke clear (Backspace/Delete) or clicking the clear icon.
 */
export const ApiKeyInput: React.FC<ApiKeyInputProps> = ({
  id,
  value,
  onChange,
  savedMasked,
  onClearSaved,
  placeholder = "输入 API 密钥",
  ariaLabel = "API 密钥",
  disabled = false,
  required = false,
  autoFocus = false,
}) => {
  const [revealed, setRevealed] = useState(false);
  const showingSavedMask = Boolean(savedMasked && value.length === 0);
  const canReveal = !showingSavedMask && value.length > 0 && !disabled;

  return (
    <div className="relative">
      <input
        id={id}
        type={canReveal && revealed ? "text" : "password"}
        autoComplete="new-password"
        value={value}
        disabled={disabled}
        required={required && !showingSavedMask}
        autoFocus={autoFocus}
        aria-label={ariaLabel}
        placeholder={showingSavedMask ? (savedMasked ?? "••••••••") : placeholder}
        onCopy={(e) => {
          if (showingSavedMask) e.preventDefault();
        }}
        onCut={(e) => {
          if (showingSavedMask) e.preventDefault();
        }}
        onKeyDown={(e) => {
          if (showingSavedMask && onClearSaved && (e.key === "Backspace" || e.key === "Delete")) {
            e.preventDefault();
            onClearSaved();
          }
        }}
        onChange={(e) => {
          onChange(e.target.value);
          if (!e.target.value) setRevealed(false);
        }}
        className={`ukb-field h-9 w-full rounded-[10px] px-3 py-1.5 font-mono text-sm text-[var(--text-primary)] ${
          showingSavedMask
            ? "placeholder:text-[var(--text-primary)]"
            : "placeholder:text-[var(--text-muted)]"
        } ${canReveal || (showingSavedMask && onClearSaved) ? "pr-10" : ""}`}
      />

      {canReveal && (
        <button
          type="button"
          onClick={() => setRevealed((v) => !v)}
          aria-label={revealed ? "隐藏密钥" : "显示密钥"}
          aria-pressed={revealed}
          className="absolute inset-y-1 right-1 inline-flex w-8 cursor-pointer items-center justify-center rounded-[8px] text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
        >
          {revealed ? (
            <EyeOff className="h-4 w-4" aria-hidden="true" />
          ) : (
            <Eye className="h-4 w-4" aria-hidden="true" />
          )}
        </button>
      )}

      {showingSavedMask && onClearSaved && !disabled && (
        <button
          type="button"
          onClick={onClearSaved}
          aria-label="清除已保存的 API 密钥"
          title="清除已保存的密钥"
          className="absolute inset-y-1 right-1 inline-flex w-8 cursor-pointer items-center justify-center rounded-[8px] text-[var(--text-muted)] transition-colors hover:bg-[var(--status-error-soft)] hover:text-[var(--status-error)]"
        >
          <X className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      )}
    </div>
  );
};
