import React from "react";

export interface SegmentedOption<T extends string> {
  value: T;
  label: string;
  disabled?: boolean;
  title?: string;
}

export interface SegmentedControlProps<T extends string> {
  id?: string;
  label: string;
  value: T;
  options: ReadonlyArray<SegmentedOption<T>>;
  disabled?: boolean;
  onChange: (next: T) => void;
  className?: string;
}

/**
 * Equal-width sliding pill segmented control modeled on DeepSeek Harness:
 * - Translucent recessed track with a raised crisp surface indicator sliding under the active tab.
 * - Full tablist / aria-selected semantics with smooth GPU transform transition.
 */
export function SegmentedControl<T extends string>({
  id,
  label,
  value,
  options,
  disabled = false,
  onChange,
  className = "",
}: SegmentedControlProps<T>): React.ReactElement {
  const activeIdx = Math.max(
    0,
    options.findIndex((opt) => opt.value === value),
  );

  return (
    <div
      role="tablist"
      aria-label={label}
      style={
        {
          "--ukb-seg-count": options.length,
          "--ukb-seg-index": activeIdx,
        } as React.CSSProperties
      }
      className={`ukb-segmented relative inline-grid auto-cols-fr grid-flow-col gap-0.5 rounded-[9px] border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-1 ${className}`}
    >
      <span
        aria-hidden="true"
        className="ukb-segmented-indicator pointer-events-none absolute top-1 left-1 h-[calc(100%-8px)] rounded-[6px] bg-[var(--bg-surface)] shadow-[var(--shadow-xs)]"
      />
      {options.map((opt) => {
        const selected = opt.value === value;
        const optDisabled = disabled || opt.disabled;
        return (
          <button
            key={opt.value}
            id={id ? `${id}-${opt.value}` : undefined}
            type="button"
            role="tab"
            aria-selected={selected}
            aria-controls={id ? `${id}-${opt.value}-panel` : undefined}
            disabled={optDisabled}
            title={opt.title}
            onClick={() => {
              if (!optDisabled && !selected) {
                onChange(opt.value);
              }
            }}
            className={`relative z-10 inline-flex h-8 cursor-pointer items-center justify-center whitespace-nowrap rounded-[8px] px-4 text-[0.8125rem] font-medium transition-colors disabled:cursor-default disabled:opacity-40 ${
              selected
                ? "text-[var(--text-primary)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            }`}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}
