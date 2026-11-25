import React, { useMemo, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  DownloadCloud,
  Plus,
  RotateCcw,
  Search,
  Trash2,
} from "lucide-react";
import { providersApi } from "../../api/providersApi";
import type { ApiProtocol, ModelInputType, ProviderModelEntry } from "../../api/providerTypes";
import { Button, Modal } from "../ui";
import { formatCapacity, parseCapacity } from "./providerCatalog";

export interface ModelListEditorProps {
  models: ProviderModelEntry[];
  onChange: (next: ProviderModelEntry[]) => void;
  overridden?: boolean;
  onReset?: () => void;
  providerId?: string;
  baseUrl?: string;
  apiProtocol: ApiProtocol;
  apiKey?: string;
  probeBlockedReason?: string;
  disabled?: boolean;
  onBusyChange?: (busy: boolean) => void;
}

export function validateModelEntries(models: readonly ProviderModelEntry[]): string | undefined {
  const seen = new Set<string>();
  for (let i = 0; i < models.length; i++) {
    const id = models[i].id.trim();
    if (!id) return `模型 #${i + 1}：模型 ID 不能为空。`;
    if (seen.has(id)) return `模型 #${i + 1}：模型 ID “${id}” 重复。`;
    seen.add(id);
  }
  return undefined;
}

export const ModelListEditor: React.FC<ModelListEditorProps> = ({
  models,
  onChange,
  overridden,
  onReset,
  providerId,
  baseUrl,
  apiProtocol,
  apiKey,
  probeBlockedReason,
  disabled = false,
  onBusyChange,
}) => {
  const [expandedSet, setExpandedSet] = useState<Set<number>>(() => new Set());
  const [capacityDrafts, setCapacityDrafts] = useState<Record<string, string>>({});
  const [fetching, setFetching] = useState(false);
  const [fetchErr, setFetchErr] = useState<string | null>(null);
  const [candidates, setCandidates] = useState<ProviderModelEntry[] | null>(null);
  const [pickedIds, setPickedIds] = useState<Set<string>>(() => new Set());
  const [searchQuery, setSearchQuery] = useState("");

  const canFetch = Boolean(providerId || baseUrl?.trim()) && !probeBlockedReason;

  const toggleExpand = (idx: number) => {
    setExpandedSet((prev) => {
      const next = new Set(prev);
      if (next.has(idx)) next.delete(idx);
      else next.add(idx);
      return next;
    });
  };

  const updateRow = (idx: number, patch: Partial<ProviderModelEntry>) => {
    onChange(models.map((item, i) => (i === idx ? { ...item, ...patch } : item)));
  };

  const removeRow = (idx: number) => {
    onChange(models.filter((_, i) => i !== idx));
    setExpandedSet((prev) => {
      const next = new Set<number>();
      for (const k of prev) {
        if (k < idx) next.add(k);
        else if (k > idx) next.add(k - 1);
      }
      return next;
    });
  };

  const handleCapacityChange = (
    idx: number,
    field: "context_window" | "max_tokens",
    raw: string,
  ) => {
    const key = `${idx}:${field}`;
    setCapacityDrafts((prev) => ({ ...prev, [key]: raw }));
    const parsed = parseCapacity(raw);
    if (parsed !== undefined) {
      updateRow(idx, { [field]: parsed });
    }
  };

  const handleToggleInputType = (idx: number, kind: ModelInputType) => {
    const current = new Set<ModelInputType>(models[idx].input_types ?? ["text"]);
    if (current.has(kind)) {
      if (current.size > 1) current.delete(kind);
    } else {
      current.add(kind);
    }
    updateRow(idx, { input_types: Array.from(current) });
  };

  const handleFetchModels = async () => {
    if (!canFetch || fetching || disabled) return;
    setFetching(true);
    onBusyChange?.(true);
    setFetchErr(null);
    try {
      const res = await providersApi.discoverModels({
        provider_id: providerId,
        base_url: baseUrl?.trim() || undefined,
        api_protocol: apiProtocol,
        api_key: apiKey?.trim() || undefined,
      });
      if (!res.models || res.models.length === 0) {
        setFetchErr("该提供商没有列出任何模型，请手动添加。");
        return;
      }
      const existingIds = new Set(models.map((m) => m.id.trim()).filter(Boolean));
      const initialPicked = new Set<string>(
        existingIds.size === 0
          ? res.models.slice(0, 8).map((m) => m.id)
          : res.models.filter((m) => existingIds.has(m.id)).map((m) => m.id),
      );
      setCandidates(res.models);
      setPickedIds(initialPicked);
      setSearchQuery("");
    } catch (err) {
      setFetchErr(err instanceof Error ? err.message : "获取可用模型失败，请手动添加。");
    } finally {
      setFetching(false);
      onBusyChange?.(false);
    }
  };

  const visibleCandidates = useMemo(() => {
    if (!candidates) return [];
    const q = searchQuery.trim().toLowerCase();
    if (!q) return candidates;
    return candidates.filter(
      (c) => c.id.toLowerCase().includes(q) || (c.name && c.name.toLowerCase().includes(q)),
    );
  }, [candidates, searchQuery]);

  const allVisibleChecked =
    visibleCandidates.length > 0 && visibleCandidates.every((c) => pickedIds.has(c.id));

  const handleToggleAllVisible = () => {
    setPickedIds((prev) => {
      const next = new Set(prev);
      for (const c of visibleCandidates) {
        if (allVisibleChecked) next.delete(c.id);
        else next.add(c.id);
      }
      return next;
    });
  };

  const handleAdoptCandidates = () => {
    if (!candidates) return;
    const listedIds = new Set(candidates.map((c) => c.id));
    const kept = models.filter((m) => {
      const id = m.id.trim();
      return !id || !listedIds.has(id) || pickedIds.has(id);
    });
    const keptIds = new Set(kept.map((m) => m.id.trim()));
    const added = candidates.filter((c) => pickedIds.has(c.id) && !keptIds.has(c.id));
    onChange([...kept, ...added]);
    setCandidates(null);
  };

  return (
    <section
      aria-label="模型目录"
      className="space-y-3 border-t border-[var(--border-divider)] pt-3.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-xs font-medium text-[var(--text-secondary)]">模型目录</div>
          {overridden !== undefined && (
            <div className="text-xs text-[var(--text-muted)]">
              {overridden ? "已自定义模型目录" : "正在使用默认模型目录"}
            </div>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          {overridden && onReset && (
            <button
              type="button"
              disabled={disabled}
              onClick={onReset}
              className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-[8px] px-2.5 text-xs font-medium text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] disabled:cursor-default disabled:opacity-40"
            >
              <RotateCcw className="h-3 w-3" aria-hidden="true" />
              <span>恢复默认模型</span>
            </button>
          )}
          <button
            type="button"
            disabled={disabled || fetching || !canFetch}
            title={
              probeBlockedReason ||
              (canFetch ? "使用当前表单地址与密钥获取远程模型列表" : "请先填写 API 地址，再获取")
            }
            onClick={() => void handleFetchModels()}
            className="inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-[8px] px-2.5 text-xs font-medium text-[var(--accent-text-soft)] transition-colors hover:bg-[var(--accent-soft)] disabled:cursor-default disabled:opacity-40"
          >
            <DownloadCloud className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{fetching ? "正在询问提供商…" : "获取可用模型"}</span>
          </button>
        </div>
      </div>

      {models.length === 0 ? (
        <p className="rounded-[12px] border border-dashed border-[var(--border-strong)] px-3 py-3 text-center text-xs text-[var(--text-muted)]">
          暂无模型条目，可点击右上角“获取可用模型”或下方“添加模型”手动填写。
        </p>
      ) : (
        <div className="space-y-2">
          {models.map((item, idx) => {
            const expanded = expandedSet.has(idx);
            const ctxDraft = capacityDrafts[`${idx}:context_window`];
            const maxDraft = capacityDrafts[`${idx}:max_tokens`];
            const ctxDisplay = ctxDraft !== undefined ? ctxDraft : formatCapacity(item.context_window);
            const maxDisplay = maxDraft !== undefined ? maxDraft : formatCapacity(item.max_tokens);
            const inputs = item.input_types ?? ["text"];

            return (
              <div
                key={idx}
                className="rounded-[12px] border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-2"
              >
                <div className="grid grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)_auto_auto] items-center gap-1.5">
                  <input
                    type="text"
                    value={item.id}
                    disabled={disabled}
                    placeholder="模型 ID（如 deepseek-chat）"
                    aria-label={`模型 ID ${idx + 1}`}
                    onChange={(e) => updateRow(idx, { id: e.target.value })}
                    className="ukb-field h-8 w-full rounded-[8px] px-2.5 font-mono text-[0.8125rem] text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                  />
                  <input
                    type="text"
                    value={item.name ?? ""}
                    disabled={disabled}
                    placeholder="显示名称（可选）"
                    aria-label={`显示名称 ${idx + 1}`}
                    onChange={(e) =>
                      updateRow(idx, { name: e.target.value ? e.target.value : undefined })
                    }
                    className="ukb-field h-8 w-full rounded-[8px] px-2.5 text-[0.8125rem] text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                  />
                  <button
                    type="button"
                    aria-label={`模型选项 ${idx + 1}`}
                    aria-expanded={expanded}
                    title="模型选项（上下文窗口 / 最大输出 / 输入类型）"
                    onClick={() => toggleExpand(idx)}
                    className="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-[8px] text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                  >
                    {expanded ? (
                      <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                  </button>
                  <button
                    type="button"
                    disabled={disabled}
                    aria-label={`删除模型 ${idx + 1}`}
                    title="删除模型"
                    onClick={() => removeRow(idx)}
                    className="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-[8px] text-[var(--text-muted)] transition-colors hover:bg-[var(--status-error-soft)] hover:text-[var(--status-error)] disabled:opacity-40"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>

                {expanded && (
                  <div className="mt-2.5 grid grid-cols-1 gap-3 border-t border-[var(--border-divider)] px-1 pt-2.5 sm:grid-cols-2">
                    <label className="space-y-1">
                      <span className="block text-xs text-[var(--text-muted)]">
                        上下文窗口（如 128K、256K、1M）
                      </span>
                      <input
                        type="text"
                        value={ctxDisplay}
                        disabled={disabled}
                        placeholder="使用提供商默认值"
                        aria-label={`上下文窗口 ${idx + 1}`}
                        onChange={(e) => handleCapacityChange(idx, "context_window", e.target.value)}
                        className="ukb-field h-8 w-full rounded-[8px] px-2.5 font-mono text-[0.8125rem] text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                      />
                    </label>
                    <label className="space-y-1">
                      <span className="block text-xs text-[var(--text-muted)]">
                        最大输出 token 数（如 8192、64K）
                      </span>
                      <input
                        type="text"
                        value={maxDisplay}
                        disabled={disabled}
                        placeholder="使用提供商默认值"
                        aria-label={`最大输出 token 数 ${idx + 1}`}
                        onChange={(e) => handleCapacityChange(idx, "max_tokens", e.target.value)}
                        className="ukb-field h-8 w-full rounded-[8px] px-2.5 font-mono text-[0.8125rem] text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                      />
                    </label>

                    <div className="sm:col-span-2">
                      <span className="mb-1.5 block text-xs text-[var(--text-muted)]">输入类型</span>
                      <div className="flex items-center gap-4 text-[0.8125rem] text-[var(--text-secondary)]">
                        <label className="inline-flex cursor-pointer items-center gap-1.5">
                          <input
                            type="checkbox"
                            checked={inputs.includes("text")}
                            disabled={disabled}
                            onChange={() => handleToggleInputType(idx, "text")}
                          />
                          <span>文本</span>
                        </label>
                        <label className="inline-flex cursor-pointer items-center gap-1.5">
                          <input
                            type="checkbox"
                            checked={inputs.includes("image")}
                            disabled={disabled}
                            onChange={() => handleToggleInputType(idx, "image")}
                          />
                          <span>图片</span>
                        </label>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <button
          type="button"
          disabled={disabled}
          onClick={() => onChange([...models, { id: "", input_types: ["text"] }])}
          className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-[10px] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 text-xs font-medium text-[var(--text-primary)] transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-40"
        >
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          <span>添加模型</span>
        </button>
      </div>

      {fetchErr && (
        <p role="alert" className="text-xs leading-relaxed text-[var(--status-error)]">
          {fetchErr}
        </p>
      )}

      {/* Searchable Multi-Select Discovered Models Modal */}
      <Modal
        open={candidates !== null}
        onOpenChange={(open) => {
          if (!open) setCandidates(null);
        }}
        title="选择模型"
        description="以下是模型提供商的可用模型，勾选的模型即为模型目录列表。"
        size="md"
      >
        <div className="space-y-3">
          <div className="flex items-center gap-2">
            <div className="relative flex-1">
              <Search
                className="pointer-events-none absolute top-1/2 left-3 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]"
                aria-hidden="true"
              />
              <input
                type="search"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="搜索模型 ID 或名称"
                aria-label="搜索模型"
                className="ukb-field h-9 w-full rounded-[10px] pl-8 pr-3 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
              />
            </div>
            <Button
              variant="ghost"
              size="xs"
              disabled={visibleCandidates.length === 0}
              onClick={handleToggleAllVisible}
            >
              {allVisibleChecked ? "取消全选" : "全选"}
            </Button>
          </div>

          {visibleCandidates.length === 0 ? (
            <p className="py-8 text-center text-sm text-[var(--text-muted)]">没有匹配的模型。</p>
          ) : (
            <ul className="max-h-72 space-y-0.5 overflow-y-auto pr-1">
              {visibleCandidates.map((cand) => (
                <li key={cand.id}>
                  <label className="flex cursor-pointer items-center gap-2.5 rounded-[10px] px-2.5 py-2 transition-colors hover:bg-[var(--bg-hover)]">
                    <input
                      type="checkbox"
                      checked={pickedIds.has(cand.id)}
                      onChange={() => {
                        setPickedIds((prev) => {
                          const next = new Set(prev);
                          if (next.has(cand.id)) next.delete(cand.id);
                          else next.add(cand.id);
                          return next;
                        });
                      }}
                    />
                    <span className="min-w-0 flex-1 truncate font-mono text-[0.8125rem] text-[var(--text-primary)]">
                      {cand.id}
                    </span>
                    {cand.context_window && (
                      <span className="shrink-0 font-mono text-xs text-[var(--text-muted)]">
                        {formatCapacity(cand.context_window)}
                      </span>
                    )}
                  </label>
                </li>
              ))}
            </ul>
          )}

          <div className="flex items-center justify-between border-t border-[var(--border-divider)] pt-3">
            <span className="text-xs text-[var(--text-muted)]">已勾选 {pickedIds.size} 个模型</span>
            <div className="flex items-center gap-2">
              <Button variant="ghost" size="sm" onClick={() => setCandidates(null)}>
                取消
              </Button>
              <Button
                variant="primary"
                size="sm"
                disabled={pickedIds.size === 0}
                onClick={handleAdoptCandidates}
              >
                更新列表
              </Button>
            </div>
          </div>
        </div>
      </Modal>
    </section>
  );
};
