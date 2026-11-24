import React, { useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  RefreshCw,
  Settings2,
  Sparkles,
  XCircle,
} from "lucide-react";
import type {
  DeferredPageItem,
  DiagnosticItem,
  PipelineStage,
  SuggestedAction,
} from "../api/types";

export type DiagnosticCategory =
  | "all"
  | "auto_repaired"
  | "soft_warning"
  | "deferred_pages"
  | "hard_error";

export interface DiagnosticInspectorProps {
  sourceId?: string;
  sourceName?: string;
  diagnostics: DiagnosticItem[];
  deferredPages?: DeferredPageItem[];
  retryingKey?: string | null;
  onRetryPage?: (sourceId: string, pagePath: string) => void;
  onRetrySource?: (sourceId: string) => void;
  onNavigateSettings?: () => void;
}

const STAGE_LABELS: Record<PipelineStage, string> = {
  acquiring: "获取原件",
  parsing: "文档解析",
  indexing: "结构索引",
  compiling_summary: "摘要编译",
  compiling_pages: "衍生页生成",
  publishing: "原子发布",
};

const ACTION_LABELS: Record<SuggestedAction, string> = {
  none: "无需额外操作",
  retry_page: "建议重试单页",
  retry_item: "建议重试文档",
  configure_parser: "建议配置增强解析器",
  configure_capacity: "建议调整上下文容量",
};

export const DiagnosticInspector: React.FC<DiagnosticInspectorProps> = ({
  sourceId = "",
  sourceName,
  diagnostics,
  deferredPages = [],
  retryingKey = null,
  onRetryPage,
  onRetrySource,
  onNavigateSettings,
}) => {
  const [category, setCategory] = useState<DiagnosticCategory>("all");

  const counts = useMemo(() => {
    let autoRepaired = 0;
    let softWarning = 0;
    let hardError = 0;
    for (const d of diagnostics) {
      if (d.severity === "auto_repaired") autoRepaired += 1;
      else if (d.severity === "soft_warning") softWarning += 1;
      else if (d.severity === "hard_error") hardError += 1;
    }
    return {
      all: diagnostics.length + deferredPages.length,
      auto_repaired: autoRepaired,
      soft_warning: softWarning,
      deferred_pages: deferredPages.length,
      hard_error: hardError,
    };
  }, [diagnostics, deferredPages]);

  const filteredDiagnostics = useMemo(() => {
    if (category === "deferred_pages") return [];
    if (category === "all") return diagnostics;
    return diagnostics.filter((d) => d.severity === category);
  }, [diagnostics, category]);

  const showDeferred = category === "all" || category === "deferred_pages";

  const tabs: Array<{
    key: DiagnosticCategory;
    label: string;
    count: number;
    tone: string;
  }> = [
    { key: "all", label: "全部", count: counts.all, tone: "text-slate-600 dark:text-slate-300" },
    {
      key: "auto_repaired",
      label: "已自动修复",
      count: counts.auto_repaired,
      tone: "text-emerald-600 dark:text-emerald-400",
    },
    {
      key: "soft_warning",
      label: "软警告",
      count: counts.soft_warning,
      tone: "text-amber-600 dark:text-amber-400",
    },
    {
      key: "deferred_pages",
      label: "待补衍生页",
      count: counts.deferred_pages,
      tone: "text-sky-600 dark:text-sky-400",
    },
    {
      key: "hard_error",
      label: "硬错误",
      count: counts.hard_error,
      tone: "text-rose-600 dark:text-rose-400",
    },
  ];

  return (
    <div
      className="rounded-xl border border-slate-200 bg-white/90 p-4 shadow-xs dark:border-slate-800 dark:bg-slate-900/70"
      data-testid="diagnostic-inspector"
    >
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-sky-500" />
          <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            诊断与自动修复检视器
          </h3>
          {sourceName && (
            <span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-600 dark:bg-slate-800 dark:text-slate-300">
              {sourceName}
            </span>
          )}
        </div>

        {sourceId && onRetrySource && (counts.hard_error > 0 || counts.deferred_pages > 0) && (
          <button
            type="button"
            onClick={() => onRetrySource(sourceId)}
            disabled={retryingKey === `source:${sourceId}`}
            className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/10 px-2.5 py-1 text-xs font-medium text-sky-700 hover:bg-sky-500/20 disabled:opacity-50 dark:text-sky-300"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${retryingKey === `source:${sourceId}` ? "animate-spin" : ""}`}
            />
            重试文档
          </button>
        )}
      </div>

      {/* Category Filter Pills */}
      <div className="mb-3 flex flex-wrap gap-1.5" role="tablist" aria-label="诊断分类筛选">
        {tabs.map((tab) => {
          const active = category === tab.key;
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setCategory(tab.key)}
              className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium transition ${
                active
                  ? "bg-slate-900 text-white dark:bg-sky-500 dark:text-slate-950"
                  : "bg-slate-100 text-slate-700 hover:bg-slate-200 dark:bg-slate-800/80 dark:text-slate-300 dark:hover:bg-slate-800"
              }`}
            >
              <span>{tab.label}</span>
              <span
                className={`rounded-full px-1.5 py-0.2 text-[11px] ${
                  active
                    ? "bg-white/20 text-inherit"
                    : `bg-white dark:bg-slate-900 ${tab.tone}`
                }`}
              >
                {tab.count}
              </span>
            </button>
          );
        })}
      </div>

      {/* Empty State */}
      {filteredDiagnostics.length === 0 && (!showDeferred || deferredPages.length === 0) ? (
        <div className="flex items-center gap-2 rounded-lg border border-dashed border-slate-200 px-3 py-5 text-xs text-slate-500 dark:border-slate-800 dark:text-slate-400">
          <CheckCircle2 className="h-4 w-4 text-emerald-500" />
          <span>当前筛选条件下没有诊断告警或待补衍生页。</span>
        </div>
      ) : (
        <div className="space-y-2">
          {/* Deferred pages list */}
          {showDeferred &&
            deferredPages.map((page) => {
              const busy = retryingKey === `page:${sourceId}:${page.page_path}`;
              return (
                <div
                  key={`deferred-${page.page_path}`}
                  className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-sky-500/30 bg-sky-500/5 p-3"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="inline-flex items-center gap-1 rounded-full bg-sky-500/15 px-2 py-0.5 text-[11px] font-semibold text-sky-700 dark:text-sky-300">
                        <Clock className="h-3 w-3" />
                        待补衍生页
                      </span>
                      <code className="truncate font-mono text-xs text-slate-800 dark:text-slate-200">
                        {page.page_path}
                      </code>
                      {page.stage && (
                        <span className="text-[11px] text-slate-500">
                          阶段：{STAGE_LABELS[page.stage]}
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-slate-700 dark:text-slate-300">
                      {page.reason_message || page.reason || "衍生页生成失败，等待补跑"}
                    </p>
                  </div>

                  {sourceId && onRetryPage && (
                    <button
                      type="button"
                      onClick={() => onRetryPage(sourceId, page.page_path)}
                      disabled={busy}
                      className="inline-flex items-center gap-1 rounded-lg bg-sky-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50"
                    >
                      <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
                      重试单页
                    </button>
                  )}
                </div>
              );
            })}

          {/* Diagnostic items */}
          {filteredDiagnostics.map((item, index) => {
            const isAuto = item.severity === "auto_repaired";
            const isSoft = item.severity === "soft_warning";
            const borderTone = isAuto
              ? "border-emerald-500/30 bg-emerald-500/5"
              : isSoft
                ? "border-amber-500/30 bg-amber-500/5"
                : "border-rose-500/35 bg-rose-500/5";
            const badgeTone = isAuto
              ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
              : isSoft
                ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                : "bg-rose-500/15 text-rose-700 dark:text-rose-300";

            const pageBusy =
              Boolean(item.target_path) &&
              retryingKey === `page:${sourceId}:${item.target_path}`;
            const sourceBusy = retryingKey === `source:${sourceId}`;

            return (
              <div
                key={`${item.code}-${item.target_path ?? index}-${index}`}
                className={`flex flex-wrap items-start justify-between gap-3 rounded-lg border p-3 ${borderTone}`}
              >
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${badgeTone}`}
                    >
                      {isAuto ? (
                        <CheckCircle2 className="h-3 w-3" />
                      ) : isSoft ? (
                        <AlertTriangle className="h-3 w-3" />
                      ) : (
                        <XCircle className="h-3 w-3" />
                      )}
                      {isAuto ? "已自动修复" : isSoft ? "软警告" : "硬错误"}
                    </span>
                    <code className="font-mono text-[11px] text-slate-600 dark:text-slate-400">
                      {item.code}
                    </code>
                    <span className="rounded bg-slate-200/70 px-1.5 py-0.5 text-[11px] text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                      {STAGE_LABELS[item.stage] ?? item.stage}
                    </span>
                    {item.target_path && (
                      <code className="truncate font-mono text-[11px] text-slate-700 dark:text-slate-300">
                        {item.target_path}
                      </code>
                    )}
                  </div>

                  <p className="text-xs leading-relaxed text-slate-800 dark:text-slate-200">
                    {item.message}
                  </p>

                  <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-500 dark:text-slate-400">
                    {item.repair_action && (
                      <span>
                        修复动作：
                        <code className="ml-1 font-mono text-emerald-700 dark:text-emerald-300">
                          {item.repair_action}
                        </code>
                      </span>
                    )}
                    <span>建议：{ACTION_LABELS[item.suggested_action]}</span>
                  </div>
                </div>

                {/* Action buttons driven by suggested_action */}
                <div className="flex shrink-0 items-center gap-1.5">
                  {item.suggested_action === "retry_page" &&
                    item.target_path &&
                    sourceId &&
                    onRetryPage && (
                      <button
                        type="button"
                        onClick={() => onRetryPage(sourceId, item.target_path!)}
                        disabled={pageBusy}
                        className="inline-flex items-center gap-1 rounded-lg bg-sky-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50"
                      >
                        <RefreshCw className={`h-3.5 w-3.5 ${pageBusy ? "animate-spin" : ""}`} />
                        重试单页
                      </button>
                    )}

                  {item.suggested_action === "retry_item" && sourceId && onRetrySource && (
                    <button
                      type="button"
                      onClick={() => onRetrySource(sourceId)}
                      disabled={sourceBusy}
                      className="inline-flex items-center gap-1 rounded-lg bg-rose-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-rose-500 disabled:opacity-50"
                    >
                      <RefreshCw className={`h-3.5 w-3.5 ${sourceBusy ? "animate-spin" : ""}`} />
                      重试文档
                    </button>
                  )}

                  {(item.suggested_action === "configure_parser" ||
                    item.suggested_action === "configure_capacity") &&
                    onNavigateSettings && (
                      <button
                        type="button"
                        onClick={onNavigateSettings}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                      >
                        <Settings2 className="h-3.5 w-3.5" />
                        前往设置
                      </button>
                    )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
