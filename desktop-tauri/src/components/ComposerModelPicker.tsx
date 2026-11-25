import React, { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, Cpu, Plus, Search } from "lucide-react";
import type { ModelProviderRecord } from "../api/providerTypes";

export interface ComposerModelPickerProps {
  providers: ModelProviderRecord[];
  activeProviderId?: string | null;
  activeModelId?: string | null;
  effectiveModel?: string | null;
  onSelectModel: (providerId: string, modelId: string) => void;
  onManageModels: () => void;
}

/**
 * Compact composer model selector modeled on DeepSeek Harness `ModelSelect`:
 * - Displays active model cleanly in the composer bar
 * - Opens a frosted provider-grouped popover with search (> 4 models) + instant switch
 * - Provides a direct shortcut to "管理 / 添加模型提供商"
 */
export const ComposerModelPicker: React.FC<ComposerModelPickerProps> = ({
  providers,
  activeProviderId,
  activeModelId,
  effectiveModel,
  onSelectModel,
  onManageModels,
}) => {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && e.target instanceof Node && !rootRef.current.contains(e.target)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const usableProviders = useMemo(
    () => providers.filter((p) => p.models.length > 0),
    [providers],
  );
  const totalModels = useMemo(
    () => usableProviders.reduce((acc, p) => acc + p.models.length, 0),
    [usableProviders],
  );

  const filteredGroups = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return usableProviders;
    return usableProviders
      .map((p) => ({
        ...p,
        models: p.models.filter(
          (m) =>
            m.id.toLowerCase().includes(q) ||
            (m.name && m.name.toLowerCase().includes(q)) ||
            p.display_name.toLowerCase().includes(q),
        ),
      }))
      .filter((p) => p.models.length > 0);
  }, [usableProviders, query]);

  const triggerLabel = useMemo(() => {
    if (activeModelId) {
      const prov = providers.find((p) => p.id === activeProviderId);
      const entry = prov?.models.find((m) => m.id === activeModelId);
      return entry?.name?.trim() || activeModelId;
    }
    if (effectiveModel) {
      const bare = effectiveModel.includes("/")
        ? effectiveModel.split("/", 2)[1]
        : effectiveModel;
      return bare || effectiveModel;
    }
    return "配置模型";
  }, [activeModelId, activeProviderId, effectiveModel, providers]);

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        onClick={() => {
          setQuery("");
          setOpen((v) => !v);
        }}
        aria-expanded={open}
        aria-haspopup="listbox"
        title="切换或管理 AI 模型"
        className="ukb-btn ukb-btn-ghost ukb-interactive inline-flex min-h-8 max-w-[200px] cursor-pointer items-center gap-1.5 rounded-full px-3 py-1 text-[0.8125rem] font-medium"
      >
        <Cpu className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" aria-hidden="true" />
        <span className="truncate">{triggerLabel}</span>
        <ChevronDown
          className={`h-3.5 w-3.5 shrink-0 text-[var(--text-muted)] transition-transform duration-150 ${
            open ? "rotate-180" : ""
          }`}
          aria-hidden="true"
        />
      </button>

      {open && (
        <div
          role="listbox"
          data-state="open"
          aria-label="选择模型"
          className="ukb-popover-surface absolute bottom-11 left-0 z-40 w-76 overflow-hidden rounded-[14px] p-1.5"
        >
          {totalModels > 4 && (
            <div className="relative mb-1.5 px-1 pt-1">
              <Search
                className="pointer-events-none absolute top-1/2 left-3.5 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]"
                aria-hidden="true"
              />
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="搜索模型..."
                aria-label="搜索模型"
                className="ukb-field h-8 w-full rounded-[8px] pl-8 pr-2.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
              />
            </div>
          )}

          <div className="max-h-60 space-y-1 overflow-y-auto">
            {filteredGroups.length === 0 ? (
              <p className="px-3 py-4 text-center text-xs text-[var(--text-muted)]">
                {usableProviders.length === 0 ? "尚未配置模型提供商" : "没有匹配的模型"}
              </p>
            ) : (
              filteredGroups.map((group) => (
                <div key={group.id} className="space-y-0.5">
                  <div className="flex items-center justify-between px-2.5 py-1 text-[11px] font-medium text-[var(--text-muted)]">
                    <span className="truncate">{group.display_name}</span>
                    {!group.has_api_key && group.key_required && (
                      <span className="text-[var(--status-error)]">未填密钥</span>
                    )}
                  </div>
                  {group.models.map((m) => {
                    const selected = activeProviderId === group.id && activeModelId === m.id;
                    return (
                      <button
                        key={`${group.id}:${m.id}`}
                        type="button"
                        role="option"
                        aria-selected={selected}
                        onClick={() => {
                          onSelectModel(group.id, m.id);
                          setOpen(false);
                        }}
                        className={`flex min-h-8 w-full cursor-pointer items-center justify-between gap-2 rounded-[8px] px-2.5 py-1.5 text-left text-[0.8125rem] transition-colors ${
                          selected
                            ? "bg-[var(--accent-soft)] font-medium text-[var(--accent-text-soft)]"
                            : "text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                        }`}
                      >
                        <span className="min-w-0 flex-1 truncate">{m.name?.trim() || m.id}</span>
                        {selected && (
                          <Check className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" aria-hidden="true" />
                        )}
                      </button>
                    );
                  })}
                </div>
              ))
            )}
          </div>

          <div className="mt-1 border-t border-[var(--border-divider)] pt-1">
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                onManageModels();
              }}
              className="flex h-8 w-full cursor-pointer items-center gap-1.5 rounded-[8px] px-2.5 text-xs font-medium text-[var(--accent-text-soft)] transition-colors hover:bg-[var(--accent-soft)]"
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>添加 / 管理模型提供商</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
