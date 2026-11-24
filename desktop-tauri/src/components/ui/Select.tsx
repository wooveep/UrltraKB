import React, { useMemo } from "react";
import * as SelectPrimitive from "@radix-ui/react-select";
import { Check, ChevronDown } from "lucide-react";
import { useModalPortalContainer } from "./Modal";

const EMPTY_VALUE_SENTINEL = "__ukb_select_empty__";

export interface SelectOption {
  value: string;
  label: string;
  description?: string;
  meta?: string;
  disabled?: boolean;
  group?: string;
}

export interface SelectProps {
  id?: string;
  name?: string;
  value: string;
  onValueChange: (value: string) => void;
  options: SelectOption[];
  placeholder?: string;
  ariaLabel?: string;
  ariaLabelledBy?: string;
  size?: "sm" | "md";
  disabled?: boolean;
  leadingIcon?: React.ReactNode;
  emptyText?: string;
  className?: string;
  contentClassName?: string;
  portalContainer?: HTMLElement | null;
  "data-testid"?: string;
}

const SIZE_CLASSES: Record<NonNullable<SelectProps["size"]>, string> = {
  sm: "min-h-8 px-2.5 py-1 text-sm rounded-[10px]",
  md: "min-h-9 px-3 py-1.5 text-sm rounded-[10px]",
};

function encodeValue(raw: string): string {
  return raw === "" ? EMPTY_VALUE_SENTINEL : raw;
}

function decodeValue(encoded: string): string {
  return encoded === EMPTY_VALUE_SENTINEL ? "" : encoded;
}

/**
 * Unified frosted-glass Select built on `@radix-ui/react-select`.
 * - Shares exact trigger height, border radius, typography (14px font-medium), and focus glow with Button/Input.
 * - Uses Portal to prevent clipping inside scroll containers or side drawers, automatically targeting
 *   the enclosing native `<dialog>` top-layer container when rendered inside `<Modal>`.
 * - Supports grouped options, optional subtitles/descriptions, right-aligned metadata, and animated ChevronDown.
 */
export const Select: React.FC<SelectProps> = ({
  id,
  name,
  value,
  onValueChange,
  options,
  placeholder = "请选择...",
  ariaLabel,
  ariaLabelledBy,
  size = "md",
  disabled = false,
  leadingIcon,
  emptyText = "暂无可选项",
  className = "",
  contentClassName = "",
  portalContainer,
  "data-testid": testId,
}) => {
  const modalContainer = useModalPortalContainer();
  const resolvedPortalContainer = portalContainer ?? modalContainer ?? undefined;

  const hasExplicitEmptyOption = useMemo(
    () => options.some((opt) => opt.value === ""),
    [options],
  );

  const rootValue = useMemo(() => {
    if (value === "") {
      return hasExplicitEmptyOption ? EMPTY_VALUE_SENTINEL : undefined;
    }
    return value;
  }, [value, hasExplicitEmptyOption]);

  const groupedOptions = useMemo(() => {
    const groups: Array<{ label: string | null; items: SelectOption[] }> = [];
    const groupMap = new Map<string | null, SelectOption[]>();

    for (const option of options) {
      const key = option.group ?? null;
      let bucket = groupMap.get(key);
      if (!bucket) {
        bucket = [];
        groupMap.set(key, bucket);
        groups.push({ label: key, items: bucket });
      }
      bucket.push(option);
    }

    return groups;
  }, [options]);

  return (
    <SelectPrimitive.Root
      name={name}
      value={rootValue}
      onValueChange={(next) => onValueChange(decodeValue(next))}
      disabled={disabled}
    >
      <SelectPrimitive.Trigger
        id={id}
        data-testid={testId}
        aria-label={ariaLabel}
        aria-labelledby={ariaLabelledBy}
        className={`ukb-field ukb-interactive group inline-flex w-full cursor-pointer items-center justify-between gap-2 text-left font-medium text-[var(--text-primary)] data-[placeholder]:font-normal data-[placeholder]:text-[var(--text-muted)] disabled:cursor-not-allowed disabled:opacity-45 ${SIZE_CLASSES[size]} ${className}`}
      >
        <span className="flex min-w-0 flex-1 items-center gap-2">
          {leadingIcon && (
            <span className="shrink-0 text-[var(--accent)]" aria-hidden="true">
              {leadingIcon}
            </span>
          )}
          <span className="min-w-0 flex-1 truncate">
            <SelectPrimitive.Value placeholder={placeholder} />
          </span>
        </span>
        <SelectPrimitive.Icon asChild>
          <ChevronDown
            className="h-4 w-4 shrink-0 text-[var(--text-muted)] transition-transform duration-150 group-data-[state=open]:rotate-180"
            aria-hidden="true"
          />
        </SelectPrimitive.Icon>
      </SelectPrimitive.Trigger>

      <SelectPrimitive.Portal container={resolvedPortalContainer}>
        <SelectPrimitive.Content
          position="popper"
          sideOffset={6}
          align="start"
          className={`ukb-popover-surface z-[70] max-h-76 min-w-[var(--radix-select-trigger-width)] max-w-[min(26rem,calc(100vw-2rem))] overflow-hidden rounded-[12px] p-1.5 text-[var(--text-primary)] ${contentClassName}`}
        >
          <SelectPrimitive.Viewport className="max-h-72 overflow-y-auto">
            {options.length === 0 ? (
              <div className="px-3 py-4 text-center text-[0.8125rem] text-[var(--text-muted)]">
                {emptyText}
              </div>
            ) : (
              groupedOptions.map((group, groupIdx) => {
                const items = group.items.map((opt) => (
                  <SelectPrimitive.Item
                    key={opt.value === "" ? EMPTY_VALUE_SENTINEL : opt.value}
                    value={encodeValue(opt.value)}
                    disabled={opt.disabled}
                    className="relative flex min-h-9 w-full cursor-pointer select-none items-center justify-between gap-3 rounded-[8px] px-3 py-1.5 text-sm font-normal text-[var(--text-primary)] outline-none transition-colors data-[disabled]:pointer-events-none data-[disabled]:opacity-45 data-[highlighted]:bg-[var(--accent-soft)]/70 data-[highlighted]:text-[var(--text-primary)] data-[state=checked]:bg-[var(--accent-soft)] data-[state=checked]:font-medium data-[state=checked]:text-[var(--accent-text-soft)]"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="min-w-0 flex-1 truncate">
                          <SelectPrimitive.ItemText>{opt.label}</SelectPrimitive.ItemText>
                        </span>
                        {opt.meta && (
                          <span className="shrink-0 font-mono text-xs font-medium text-[var(--text-muted)] tabular-nums">
                            {opt.meta}
                          </span>
                        )}
                      </div>
                      {opt.description && (
                        <div className="mt-0.5 truncate text-[0.8125rem] font-normal leading-snug text-[var(--text-muted)]">
                          {opt.description}
                        </div>
                      )}
                    </div>

                    <SelectPrimitive.ItemIndicator className="flex h-4 w-4 shrink-0 items-center justify-center text-[var(--accent)]">
                      <Check className="h-4 w-4 stroke-[2.2]" aria-hidden="true" />
                    </SelectPrimitive.ItemIndicator>
                  </SelectPrimitive.Item>
                ));

                if (!group.label) {
                  return <React.Fragment key={`ungrouped-${groupIdx}`}>{items}</React.Fragment>;
                }

                return (
                  <SelectPrimitive.Group
                    key={group.label}
                    className={
                      groupIdx > 0 ? "mt-1.5 border-t border-[var(--border-divider)] pt-1.5" : ""
                    }
                  >
                    <SelectPrimitive.Label className="px-3 py-1.5 text-xs font-medium tracking-wide text-[var(--text-muted)]">
                      {group.label}
                    </SelectPrimitive.Label>
                    {items}
                  </SelectPrimitive.Group>
                );
              })
            )}
          </SelectPrimitive.Viewport>
        </SelectPrimitive.Content>
      </SelectPrimitive.Portal>
    </SelectPrimitive.Root>
  );
};
