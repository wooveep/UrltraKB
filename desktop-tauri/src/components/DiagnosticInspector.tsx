import React, { useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  Clock,
  RefreshCw,
  Settings2,
  Wrench,
  XCircle,
} from "lucide-react";
import { pendingDeferredPages } from "../api/deferredPages";
import type {
  DeferredPageItem,
  DiagnosticItem,
  PipelineStage,
  SuggestedAction,
} from "../api/types";
import { Badge, Button, type BadgeTone } from "./ui";
import { OcrRecoveryNotice } from "./OcrRecoveryNotice";

export type DiagnosticCategory =
  | "all"
  | "auto_repaired"
  | "soft_warning"
  | "deferred_pages"
  | "hard_error";

export interface DiagnosticInspectorProps {
  kb?: string;
  sourceId?: string;
  sourceName?: string;
  diagnostics: DiagnosticItem[];
  deferredPages?: DeferredPageItem[];
  vlmUnknownPages?: number[];
  vlmRevalidationPages?: number[];
  retryingKey?: string | null;
  collapsible?: boolean;
  defaultCollapsed?: boolean;
  onRetryPage?: (
    sourceId: string, pagePath: string, unitRevisionId?: string, deferredOnly?: boolean,
  ) => void;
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
  retry_page: "建议补跑单页",
  retry_item: "建议重试文档",
  configure_parser: "建议配置增强解析器",
  configure_capacity: "建议调整上下文容量",
};

export const DiagnosticInspector: React.FC<DiagnosticInspectorProps> = ({
  kb,
  sourceId = "",
  sourceName,
  diagnostics,
  deferredPages = [],
  vlmUnknownPages = [],
  vlmRevalidationPages = [],
  retryingKey = null,
  collapsible = false,
  defaultCollapsed = false,
  onRetryPage,
  onRetrySource,
  onNavigateSettings,
}) => {
  const [category, setCategory] = useState<DiagnosticCategory>("all");
  const [collapsed, setCollapsed] = useState(defaultCollapsed);
  const pendingPages = useMemo(() => pendingDeferredPages(deferredPages, true), [deferredPages]);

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
      all: diagnostics.length + pendingPages.length,
      auto_repaired: autoRepaired,
      soft_warning: softWarning,
      deferred_pages: pendingPages.length,
      hard_error: hardError,
    };
  }, [diagnostics, pendingPages]);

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
    tone: BadgeTone;
  }> = [
    { key: "all", label: "全部", count: counts.all, tone: "neutral" },
    { key: "auto_repaired", label: "已自动修复", count: counts.auto_repaired, tone: "repaired" },
    { key: "soft_warning", label: "软警告", count: counts.soft_warning, tone: "warning" },
    { key: "deferred_pages", label: "待补衍生页", count: counts.deferred_pages, tone: "deferred" },
    { key: "hard_error", label: "硬错误", count: counts.hard_error, tone: "error" },
  ];

  return (
    <div
      className="rounded-2xl bg-[var(--bg-elevated)]/55 p-4"
      data-testid="diagnostic-inspector"
    >
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          {collapsible ? (
            <button
              type="button"
              onClick={() => setCollapsed((c) => !c)}
              aria-expanded={!collapsed}
              className="inline-flex cursor-pointer items-center gap-1.5 text-left text-sm font-semibold text-[var(--text-primary)]"
            >
              <ChevronDown
                className={`h-4 w-4 text-[var(--text-muted)] transition-transform ${
                  collapsed ? "-rotate-90" : ""
                }`}
                aria-hidden="true"
              />
              <Wrench className="h-4 w-4 text-[var(--text-secondary)]" aria-hidden="true" />
              <span>容错诊断检视器</span>
            </button>
          ) : (
            <div className="flex items-center gap-2">
              <Wrench className="h-4 w-4 text-[var(--text-secondary)]" aria-hidden="true" />
              <h3 className="text-sm font-semibold tracking-[-0.01em] text-[var(--text-primary)]">
                诊断与自动修复检视器
              </h3>
            </div>
          )}
          {sourceName && (
            <span className="truncate rounded-md bg-[var(--bg-surface)] px-2 py-0.5 font-mono text-xs font-medium text-[var(--text-secondary)]">
              {sourceName}
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
          {sourceId && onRetrySource &&
            (counts.hard_error > 0 || counts.deferred_pages > 0 || vlmRevalidationPages.length > 0) && (
            <Button
              variant="subtle"
              size="xs"
              loading={retryingKey === `source:${sourceId}`}
              icon={<RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />}
              onClick={() => onRetrySource(sourceId)}
            >
              重试文档
            </Button>
          )}
        </div>
      </div>

      {!collapsed && (
        <div className="mt-3 space-y-3">
          {kb && sourceId && vlmUnknownPages.length > 0 && (
            <OcrRecoveryNotice key={`${kb}:${sourceId}`} kb={kb} sourceId={sourceId} pages={vlmUnknownPages} />
          )}
          {vlmRevalidationPages.length > 0 && (
            <p className="text-sm">第 {vlmRevalidationPages.join("、")} 页的旧 OCR 结果需要重新核验。</p>
          )}
          {/* Category Filter Pills */}
          <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="诊断分类筛选">
            {tabs.map((tab) => {
              const active = category === tab.key;
              return (
                <button
                  key={tab.key}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setCategory(tab.key)}
                  className={`ukb-interactive inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-3 py-1 text-[0.8125rem] font-medium ${
                    active
                      ? "border-transparent bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <span>{tab.label}</span>
                  <span
                    className={`rounded-full px-1.5 py-0.5 text-xs font-medium tabular-nums ${
                      active
                        ? "bg-[var(--bg-surface)]/85 text-[var(--accent-text-soft)]"
                        : "bg-[var(--bg-elevated)] text-[var(--text-muted)]"
                    }`}
                  >
                    {tab.count}
                  </span>
                </button>
              );
            })}
          </div>

          {/* Empty State */}
          {filteredDiagnostics.length === 0 && (!showDeferred || pendingPages.length === 0) ? (
            <div className="flex items-center gap-2 rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--bg-surface)]/60 px-3.5 py-4 text-[0.8125rem] text-[var(--text-muted)]">
              <CheckCircle2
                className="h-4 w-4 shrink-0 text-[var(--status-repaired)]"
                aria-hidden="true"
              />
              <span>当前筛选条件下没有诊断告警或待补衍生页。</span>
            </div>
          ) : (
            <div className="space-y-2.5">
              {/* Deferred pages cards */}
              {showDeferred &&
                pendingPages.map((page) => {
                  const revision = page.unit_revision_id ?? undefined;
                  const pageKey = revision ? `${page.page_path}:${revision}` : page.page_path;
                  const busy = retryingKey === `page:${sourceId}:${pageKey}`;
                  return (
                    <div
                      key={`deferred-${pageKey}`}
                      className="ukb-semantic-card ukb-semantic-deferred flex flex-wrap items-start justify-between gap-3 rounded-xl p-3.5"
                    >
                      <div className="min-w-0 flex-1 space-y-1.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge
                            tone="deferred"
                            icon={<Clock className="h-3.5 w-3.5" aria-hidden="true" />}
                          >
                            待补衍生页
                          </Badge>
                          <code className="truncate font-mono text-[0.8125rem] font-medium text-[var(--text-primary)]">
                            {page.page_path}
                          </code>
                          {page.unit_label && <Badge tone="neutral">{page.unit_label}</Badge>}
                          {page.stage && (
                            <span className="rounded-md bg-[var(--bg-elevated)] px-2 py-0.5 text-xs font-medium text-[var(--text-muted)]">
                              {STAGE_LABELS[page.stage]}
                            </span>
                          )}
                        </div>
                        <p className="text-[0.8125rem] leading-normal text-[var(--text-secondary)]">
                          {page.reason_message || page.reason || "衍生页生成失败，等待断点补跑"}
                        </p>
                      </div>

                      {sourceId && onRetryPage && (
                        <Button
                          variant="subtle"
                          size="xs"
                          loading={busy}
                          icon={<RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />}
                          onClick={() => onRetryPage(sourceId, page.page_path, revision, true)}
                        >
                          重试单页
                        </Button>
                      )}
                    </div>
                  );
                })}

              {/* Diagnostic item cards */}
              {filteredDiagnostics.map((item, index) => {
                const isAuto = item.severity === "auto_repaired";
                const isSoft = item.severity === "soft_warning";
                const tone: BadgeTone = isAuto ? "repaired" : isSoft ? "warning" : "error";
                const semanticStrip = isAuto
                  ? "ukb-semantic-repaired"
                  : isSoft
                    ? "ukb-semantic-warning"
                    : "ukb-semantic-error";

                const pageBusy =
                  Boolean(item.target_path) &&
                  retryingKey === `page:${sourceId}:${item.target_path}`;
                const sourceBusy = retryingKey === `source:${sourceId}`;

                return (
                  <div
                    key={`${item.code}-${item.target_path ?? index}-${index}`}
                    className={`ukb-semantic-card ${semanticStrip} flex flex-wrap items-start justify-between gap-3 rounded-xl p-3.5`}
                  >
                    <div className="min-w-0 flex-1 space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge
                          tone={tone}
                          icon={
                            isAuto ? (
                              <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                            ) : isSoft ? (
                              <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                            ) : (
                              <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                            )
                          }
                        >
                          {isAuto ? "已自动修复" : isSoft ? "软警告" : "硬错误"}
                        </Badge>
                        <code className="font-mono text-xs font-medium text-[var(--text-muted)]">
                          {item.code}
                        </code>
                        <span className="rounded-md bg-[var(--bg-elevated)] px-2 py-0.5 text-xs font-medium text-[var(--text-secondary)]">
                          {STAGE_LABELS[item.stage] ?? item.stage}
                        </span>
                        {item.target_path && (
                          <code className="truncate font-mono text-xs font-medium text-[var(--text-secondary)]">
                            {item.target_path}
                          </code>
                        )}
                      </div>

                      <p className="text-sm leading-relaxed text-[var(--text-primary)]">
                        {item.message}
                      </p>

                      <div className="flex flex-wrap items-center gap-3 text-[0.8125rem] text-[var(--text-muted)]">
                        {item.repair_action && (
                          <span className="inline-flex items-center gap-1">
                            <Wrench
                              className="h-3.5 w-3.5 text-[var(--status-repaired)]"
                              aria-hidden="true"
                            />
                            <span>修复动作：</span>
                            <code className="rounded bg-[var(--bg-elevated)] px-1.5 py-0.5 font-mono text-xs font-medium text-[var(--status-repaired)]">
                              {item.repair_action}
                            </code>
                          </span>
                        )}
                        <span>{ACTION_LABELS[item.suggested_action]}</span>
                      </div>
                    </div>

                    {/* Action buttons driven by suggested_action */}
                    <div className="flex shrink-0 items-center gap-1.5">
                      {item.suggested_action === "retry_page" &&
                        item.target_path &&
                        sourceId &&
                        onRetryPage && (
                          <Button
                            variant="subtle"
                            size="xs"
                            loading={pageBusy}
                            icon={<RefreshCw className="h-3 w-3" aria-hidden="true" />}
                            onClick={() => onRetryPage(sourceId, item.target_path!)}
                          >
                            重试单页
                          </Button>
                        )}

                      {item.suggested_action === "retry_item" && sourceId && onRetrySource && (
                        <Button
                          variant="danger"
                          size="xs"
                          loading={sourceBusy}
                          icon={<RefreshCw className="h-3 w-3" aria-hidden="true" />}
                          onClick={() => onRetrySource(sourceId)}
                        >
                          重试文档
                        </Button>
                      )}

                      {(item.suggested_action === "configure_parser" ||
                        item.suggested_action === "configure_capacity") &&
                        onNavigateSettings && (
                          <Button
                            variant="secondary"
                            size="xs"
                            icon={<Settings2 className="h-3 w-3" aria-hidden="true" />}
                            onClick={onNavigateSettings}
                          >
                            前往设置
                          </Button>
                        )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
