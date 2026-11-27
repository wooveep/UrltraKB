import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  ArrowUpRight,
  Check,
  HeartPulse,
  RefreshCw,
  Square,
  X,
} from "lucide-react";
import { apiClient } from "../api/client";
import { currentPendingDeferredPages, hasPersistedDiagnostics } from "../api/deferredPages";
import type { PipelineStage } from "../api/types";
import { useAppStore } from "../store/useAppStore";
import { DiagnosticInspector } from "./DiagnosticInspector";
import {
  Badge,
  Button,
  EmptyState,
  getTaskStatusTone,
  getUnitStatusTone,
  isUnitFailed,
  isUnitRetryable,
  isUnitSucceeded,
} from "./ui";

const STAGE_ORDER: PipelineStage[] = [
  "acquiring",
  "parsing",
  "indexing",
  "compiling_summary",
  "compiling_pages",
  "publishing",
];

const STAGE_CN: Record<PipelineStage, string> = {
  acquiring: "获取",
  parsing: "解析",
  indexing: "索引",
  compiling_summary: "摘要",
  compiling_pages: "衍生页",
  publishing: "发布",
};

export interface TaskDiagnosticsDrawerProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/**
 * Global right-side slide-over drawer for 6-stage import progress, 15s heartbeat,
 * live token telemetry, auto-repair diagnostics, and one-click single-page/doc retries.
 * Built on native `<dialog>` with `showModal()` for top-layer focus/Esc handling.
 */
export const TaskDiagnosticsDrawer: React.FC<TaskDiagnosticsDrawerProps> = ({
  open,
  onOpenChange,
}) => {
  const {
    activeKb,
    activeTaskId,
    setActiveTaskId,
    tasksById,
    upsertTask,
    diagnosticsBySource,
    upsertSourceDiagnostics,
    lastHeartbeatAt,
    liveUsage,
    openLibrarySpace,
    setActiveNav,
    pushToast,
  } = useAppStore();

  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const titleId = useId();

  const [selectedRetrySources, setSelectedRetrySources] = useState<Record<string, string>>({});
  const [retryingKey, setRetryingKey] = useState<string | null>(null);
  const [expandedSourceId, setExpandedSourceId] = useState<string | null>(null);

  const hasActiveTasks = Object.values(tasksById).some((t) =>
    ["running", "queued", "waiting", "stopping"].includes(t.status.toLowerCase()),
  );

  const tasksQuery = useQuery({
    queryKey: ["runtime-tasks", activeKb],
    queryFn: async () => {
      const res = await apiClient.listRuntimeTasks(activeKb || undefined);
      for (const t of res.tasks) upsertTask(t);
      return res.tasks;
    },
    enabled: Boolean(open && activeKb),
    refetchInterval: open && hasActiveTasks ? 2500 : false,
    retry: false,
  });

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open) {
      if (!dialog.open) {
        if (typeof dialog.showModal === "function") dialog.showModal();
        else dialog.setAttribute("open", "");
      }
    } else if (dialog.open) {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
    }
  }, [open]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const handleClose = () => {
      dialog.returnValue = "";
      onOpenChange(false);
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && typeof dialog.showModal !== "function") {
        e.preventDefault();
        onOpenChange(false);
      }
    };
    const supportsClosedBy =
      typeof HTMLDialogElement !== "undefined" && "closedBy" in HTMLDialogElement.prototype;
    let pressedOutside = false;
    const isOutside = (e: PointerEvent) => {
      const rect = dialog.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) return false;
      return (
        e.clientX < rect.left ||
        e.clientX > rect.right ||
        e.clientY < rect.top ||
        e.clientY > rect.bottom
      );
    };
    const onPointerDown = (e: PointerEvent) => {
      pressedOutside = isOutside(e);
    };
    const onPointerUp = (e: PointerEvent) => {
      if (pressedOutside && isOutside(e)) {
        pressedOutside = false;
        if (typeof dialog.close === "function") dialog.close();
        else onOpenChange(false);
      }
    };

    dialog.addEventListener("close", handleClose);
    dialog.addEventListener("keydown", handleKeyDown);
    if (!supportsClosedBy) {
      dialog.addEventListener("pointerdown", onPointerDown);
      dialog.addEventListener("pointerup", onPointerUp);
    }
    return () => {
      dialog.removeEventListener("close", handleClose);
      dialog.removeEventListener("keydown", handleKeyDown);
      if (!supportsClosedBy) {
        dialog.removeEventListener("pointerdown", onPointerDown);
        dialog.removeEventListener("pointerup", onPointerUp);
      }
    };
  }, [open, onOpenChange]);

  const allTasks = useMemo(() => {
    const activeStates = new Set(["running", "queued", "waiting", "stopping"]);
    return Object.values(tasksById).sort((a, b) => {
      const aActive = activeStates.has(a.status.toLowerCase()) ? 1 : 0;
      const bActive = activeStates.has(b.status.toLowerCase()) ? 1 : 0;
      if (aActive !== bActive) return bActive - aActive;
      return (b.updated_at || b.created_at || "").localeCompare(
        a.updated_at || a.created_at || "",
      );
    });
  }, [tasksById]);
  const currentTask = activeTaskId ? tasksById[activeTaskId] : allTasks[0];
  const effectiveUsage = liveUsage.calls > 0 ? liveUsage : (currentTask?.usage ?? liveUsage);
  const unitViews = useMemo(() => (currentTask?.units ?? []).map((unit) => {
    const saved = diagnosticsBySource[unit.source_id];
    const persisted = saved?.kb === currentTask?.kb ? saved : undefined;
    const mergedDiags = persisted?.diagnostics.length ? persisted.diagnostics : unit.diagnostics;
    const mergedDeferred = currentPendingDeferredPages(persisted, unit.deferred_pages);
    const resolvedPartial = unit.status.toUpperCase() === "PARTIAL_PUBLISHED" &&
      hasPersistedDiagnostics(persisted) && mergedDeferred.length === 0 &&
      !mergedDiags.some((diag) => diag.severity === "hard_error");
    const canRetry = !resolvedPartial && isUnitRetryable(unit.status, mergedDeferred.length);
    const retryTarget = JSON.stringify([
      currentTask?.task_id, unit.status,
      mergedDeferred.map((page) => [page.unit_revision_id, page.page_path]).sort(),
    ]);
    return { unit, mergedDiags, mergedDeferred, canRetry, retryTarget, persisted };
  }), [currentTask, diagnosticsBySource]);
  const selectedUnits = unitViews.filter(({ unit, canRetry, retryTarget }) =>
    canRetry && selectedRetrySources[unit.source_id] === retryTarget
  );
  const selectedCount = selectedUnits.length;

  useEffect(() => {
    setSelectedRetrySources((previous) => {
      const entries = unitViews.filter(({ unit, canRetry, retryTarget }) =>
        canRetry && previous[unit.source_id] === retryTarget
      ).map(({ unit, retryTarget }) => [unit.source_id, retryTarget]);
      return entries.length === Object.keys(previous).length ? previous : Object.fromEntries(entries);
    });
  }, [unitViews]);

  const handleStopTask = async (taskId: string) => {
    try {
      await apiClient.stopRuntimeTask(taskId);
      pushToast({ title: `已发送停止指令至 ${taskId}`, tone: "info" });
      void tasksQuery.refetch();
    } catch (err) {
      pushToast({
        title: "停止任务失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    }
  };

  const handleResumeQueuedRetry = async (taskId: string) => {
    setRetryingKey(taskId);
    try {
      const resumed = await apiClient.retryRuntimeTask(taskId);
      upsertTask(resumed.task);
      setActiveTaskId(resumed.task_id);
    } catch (err) {
      pushToast({
        title: "继续待补页失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setRetryingKey(null);
    }
  };

  const handleRetrySelectedSources = async () => {
    if (!currentTask || !activeKb) return;
    if (selectedUnits.length === 0) return;

    setRetryingKey("batch");
    try {
      let lastId = currentTask.task_id;
      for (const { unit, mergedDeferred } of selectedUnits) {
        const paths = [...new Set(mergedDeferred.map((page) => page.page_path))];
        const revision = mergedDeferred[0]?.unit_revision_id;
        const oneRevision = revision && mergedDeferred.every((page) => page.unit_revision_id === revision);
        const res = await apiClient.retrySourcePages(unit.source_id, {
          kb: currentTask.kb || activeKb,
          ...(paths.length ? { page_paths: paths, deferred_only: true } : { full_source: true }),
          ...(oneRevision ? { unit_revision_id: revision } : {}),
        });
        upsertTask(res.task);
        lastId = res.task_id;
      }
      setActiveTaskId(lastId);
      setSelectedRetrySources({});
      pushToast({ title: `已提交 ${selectedUnits.length} 篇文档断点补跑`, tone: "success" });
    } catch (err) {
      pushToast({
        title: "批量重试失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setRetryingKey(null);
    }
  };

  const handleRetryPage = async (
    sourceId: string, pagePath: string, unitRevisionId?: string, deferredOnly?: boolean,
  ) => {
    if (!activeKb) return;
    setRetryingKey(`page:${sourceId}:${pagePath}${unitRevisionId ? `:${unitRevisionId}` : ""}`);
    try {
      const res = await apiClient.retrySourcePages(sourceId, {
        kb: activeKb,
        page_paths: [pagePath],
        ...(deferredOnly ? { deferred_only: true } : {}),
        ...(unitRevisionId ? { unit_revision_id: unitRevisionId } : {}),
      });
      upsertTask(res.task);
      pushToast({ title: `已触发单页补跑：${pagePath}`, tone: "success" });
    } catch (err) {
      pushToast({
        title: "单页补跑失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setRetryingKey(null);
    }
  };

  const handleRetrySource = async (sourceId: string) => {
    if (!activeKb) return;
    setRetryingKey(`source:${sourceId}`);
    try {
      const res = await apiClient.retrySourcePages(sourceId, {
        kb: activeKb,
        full_source: true,
      });
      upsertTask(res.task);
      setActiveTaskId(res.task_id);
      pushToast({ title: `已触发文档重试：${sourceId}`, tone: "success" });
    } catch (err) {
      pushToast({
        title: "文档重试失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setRetryingKey(null);
    }
  };

  const handleRefreshDiag = async (sourceId: string) => {
    if (!activeKb) return;
    try {
      const diag = await apiClient.getSourceDiagnostics(sourceId, activeKb);
      upsertSourceDiagnostics(diag);
    } catch {
      // best-effort sync
    }
  };

  if (!open) return null;

  return (
    <dialog
      ref={dialogRef}
      {...({ closedby: "any" } as Record<string, string>)}
      aria-labelledby={titleId}
      data-testid="task-diagnostics-drawer"
      className="ukb-drawer-dialog ukb-frosted fixed inset-y-3 right-3 left-auto m-0 flex h-[calc(100vh-1.5rem)] max-h-none w-[min(580px,calc(100vw-1.5rem))] max-w-none flex-col overflow-hidden rounded-[20px] text-[var(--text-primary)] shadow-[var(--shadow-modal)]"
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-3 border-b border-[var(--border-divider)] px-5 py-4">
        <div className="min-w-0">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent-text-soft)]">
              <Activity className="h-4 w-4" aria-hidden="true" />
            </span>
            <h1
              id={titleId}
              className="truncate text-base font-semibold tracking-[-0.01em] text-[var(--text-primary)]"
            >
              任务与容错诊断抽屉
            </h1>
          </div>
          <p className="mt-1 text-[0.8125rem] leading-normal text-[var(--text-muted)]">
            随时追踪 6 阶段编译进度、自动修复明细与一键补跑单页，无需离开当前工作区
          </p>
        </div>

        <button
          type="button"
          autoFocus
          onClick={() => onOpenChange(false)}
          aria-label="关闭任务与诊断抽屉"
          className="inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-xl text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      {/* Live Telemetry Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-divider)] px-5 py-2.5 text-[0.8125rem]">
        <div className="inline-flex items-center gap-1.5 text-[var(--text-secondary)]">
          <HeartPulse
            className="h-4 w-4 text-[var(--status-repaired)]"
            aria-hidden="true"
          />
          <span>
            15s 心跳：
            {lastHeartbeatAt ? new Date(lastHeartbeatAt).toLocaleTimeString() : "等待实时流"}
          </span>
        </div>
        <div className="flex items-center gap-2 font-mono text-xs text-[var(--text-muted)] tabular-nums">
          <span>
            {effectiveUsage.prompt_tokens.toLocaleString()} in ·{" "}
            {effectiveUsage.completion_tokens.toLocaleString()} out
          </span>
          <span className="rounded-full bg-[var(--bg-elevated)] px-2.5 py-0.5 text-xs font-medium">
            {effectiveUsage.calls} calls
          </span>
        </div>
      </div>

      {/* Task Switcher & Actions */}
      {(allTasks.length > 0 || currentTask) && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-divider)] px-5 py-2.5">
          <div className="flex flex-wrap items-center gap-1.5">
            {allTasks.slice(0, 5).map((t) => {
              const active = currentTask?.task_id === t.task_id;
              return (
                <button
                  key={t.task_id}
                  type="button"
                  onClick={() => setActiveTaskId(t.task_id)}
                  className={`inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-3 py-1 font-mono text-xs font-medium ${
                    active
                      ? "border-transparent bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 text-[var(--text-muted)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <span>{t.task_id}</span>
                  <Badge tone={getTaskStatusTone(t.status)} className="px-2 py-0 text-xs">
                    {t.status}
                  </Badge>
                </button>
              );
            })}
          </div>

          <div className="flex items-center gap-1.5">
            {currentTask?.queued_retry_recoverable &&
              !allTasks.some((task) => task.retry_of === currentTask.task_id) && (
                <Button
                  variant="primary"
                  size="xs"
                  loading={retryingKey === currentTask.task_id}
                  onClick={() => void handleResumeQueuedRetry(currentTask.task_id)}
                >
                  继续已选待补页
                </Button>
              )}
            {selectedCount > 0 && (
              <Button
                variant="primary"
                size="xs"
                loading={retryingKey === "batch"}
                icon={<RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />}
                onClick={() => void handleRetrySelectedSources()}
              >
                补跑已选 ({selectedCount})
              </Button>
            )}
            {currentTask?.status === "running" && (
              <Button
                variant="danger"
                size="xs"
                icon={<Square className="h-3.5 w-3.5" aria-hidden="true" />}
                onClick={() => void handleStopTask(currentTask.task_id)}
              >
                停止批次
              </Button>
            )}
          </div>
        </div>
      )}

      {/* Scrollable Units + 6-Stage Progress + Diagnostic Inspector */}
      <div className="flex-1 space-y-4 overflow-y-auto p-5">
        {!currentTask || currentTask.units.length === 0 ? (
          <EmptyState
            compact
            icon={<Activity className="h-5 w-5" aria-hidden="true" />}
            title="当前暂无活动导入任务"
            description="把 PDF / Office / Markdown 拖入窗口任意位置，或点击侧栏「导入资料」即可实时追踪 6 阶段编译进度与容错修复。"
          />
        ) : (
          unitViews.map(({ unit, mergedDiags, mergedDeferred, canRetry, retryTarget, persisted }) => {
            const stageIdx = unit.stage ? STAGE_ORDER.indexOf(unit.stage) : -1;
            const succeeded = isUnitSucceeded(unit.status);
            const failed = isUnitFailed(unit.status);
            const expanded =
              expandedSourceId === unit.source_id ||
              failed ||
              Boolean(persisted?.vlm_unknown_pages?.length || persisted?.vlm_revalidation_pages?.length) ||
              mergedDiags.length > 0 ||
              mergedDeferred.length > 0;

            return (
              <div
                key={unit.source_id}
                className="ukb-card rounded-2xl p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    {canRetry && (
                      <input
                        type="checkbox"
                        aria-label={`勾选补跑 ${unit.name}`}
                        checked={selectedRetrySources[unit.source_id] === retryTarget}
                        onChange={(e) =>
                          setSelectedRetrySources((prev) => ({
                            ...prev,
                            [unit.source_id]: e.target.checked ? retryTarget : "",
                          }))
                        }
                        className="h-4 w-4 cursor-pointer rounded"
                      />
                    )}
                    <span className="truncate text-sm font-medium text-[var(--text-primary)]">
                      {unit.name}
                    </span>
                    <Badge tone={getUnitStatusTone(unit.status)} dot>
                      {unit.status}
                    </Badge>
                    {unit.progress && (
                      <span className="font-mono text-xs font-medium text-[var(--text-muted)] tabular-nums">
                        {unit.progress.current}
                        {unit.progress.total ? `/${unit.progress.total}` : ""} {unit.progress.unit}
                      </span>
                    )}
                  </div>

                  <button
                    type="button"
                    onClick={() => {
                      setExpandedSourceId(
                        expandedSourceId === unit.source_id ? null : unit.source_id,
                      );
                      void handleRefreshDiag(unit.source_id);
                    }}
                    className="cursor-pointer text-[0.8125rem] font-medium text-[var(--accent)] hover:underline"
                  >
                    {expanded ? "收起诊断" : "查看诊断"}
                  </button>
                </div>

                {/* 6-Stage Visual Stepper */}
                <div
                  className="mt-3.5 grid grid-cols-6 gap-1.5"
                  role="list"
                  aria-label={`${unit.name} 6 阶段进度`}
                >
                  {STAGE_ORDER.map((st, idx) => {
                    const done = succeeded || (stageIdx >= 0 && idx < stageIdx);
                    const current = idx === stageIdx && unit.status === "RUNNING";
                    const failedHere = failed && idx === Math.max(0, stageIdx);
                    return (
                      <div key={st} role="listitem" className="space-y-1.5">
                        <div className="flex items-center gap-1">
                          <span
                            className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-xs font-medium tabular-nums ${
                              failedHere
                                ? "bg-[var(--status-error)] text-white"
                                : done
                                  ? "bg-[var(--status-repaired)] text-white"
                                  : current
                                    ? "bg-[var(--accent)] text-white ukb-motion-progress"
                                    : "bg-[var(--bg-elevated)] text-[var(--text-muted)]"
                            }`}
                          >
                            {done ? <Check className="h-3 w-3" aria-hidden="true" /> : idx + 1}
                          </span>
                          <div
                            className={`h-1 flex-1 rounded-full ${
                              failedHere
                                ? "bg-[var(--status-error)]"
                                : done
                                  ? "bg-[var(--status-repaired)]"
                                  : current
                                    ? "bg-[var(--accent)] ukb-motion-progress"
                                    : "bg-[var(--border-subtle)]"
                            }`}
                          />
                        </div>
                        <div
                          className={`text-xs font-medium ${
                            current
                              ? "text-[var(--accent-text-soft)]"
                              : done
                                ? "text-[var(--text-secondary)]"
                                : "text-[var(--text-muted)]"
                          }`}
                        >
                          {STAGE_CN[st]}
                        </div>
                      </div>
                    );
                  })}
                </div>

                {/* Live step banner while unit is actively running or queued */}
                {(unit.status === "RUNNING" || unit.status === "PENDING") && (
                  <div
                    role="status"
                    aria-live="polite"
                    className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/55 px-3 py-2 text-xs text-[var(--text-secondary)]"
                  >
                    <div className="flex min-w-0 items-center gap-2">
                      <span
                        className={`h-2 w-2 shrink-0 rounded-full ${
                          unit.status === "RUNNING"
                            ? "bg-[var(--accent)] ukb-motion-pulse"
                            : "bg-[var(--text-muted)]"
                        }`}
                        aria-hidden="true"
                      />
                      <span className="truncate font-medium text-[var(--text-primary)]">
                        {unit.stage ? `当前阶段：${STAGE_CN[unit.stage]}` : "准备执行"}
                        {unit.message ? ` · ${unit.message}` : ""}
                      </span>
                    </div>
                    {unit.progress && (
                      <span className="shrink-0 font-mono text-xs text-[var(--text-muted)] tabular-nums">
                        {unit.progress.current}
                        {unit.progress.total ? `/${unit.progress.total}` : ""} {unit.progress.unit}
                        {unit.progress.percent != null ? ` (${Math.round(unit.progress.percent)}%)` : ""}
                      </span>
                    )}
                  </div>
                )}

                {/* Inline failure message callout when unit failed */}
                {failed && unit.message && (
                  <div
                    role="alert"
                    className="mt-3 rounded-xl border border-[var(--status-error)]/30 bg-[var(--status-error)]/8 px-3.5 py-2.5 text-[0.8125rem] leading-relaxed text-[var(--status-error)]"
                  >
                    {unit.message}
                  </div>
                )}

                {expanded && (
                  <div className="mt-3.5">
                    <DiagnosticInspector
                      kb={currentTask.kb || activeKb}
                      sourceId={unit.source_id}
                      sourceName={unit.name}
                      diagnostics={mergedDiags}
                      deferredPages={mergedDeferred}
                      vlmUnknownPages={persisted?.vlm_unknown_pages}
                      vlmRevalidationPages={persisted?.vlm_revalidation_pages}
                      retryingKey={retryingKey}
                      collapsible
                      onRetryPage={(sid, path, revision, deferred) =>
                        void handleRetryPage(sid, path, revision, deferred)}
                      onRetrySource={(sid) => void handleRetrySource(sid)}
                      onNavigateSettings={() => {
                        onOpenChange(false);
                        setActiveNav("settings");
                      }}
                    />
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      {/* Footer Shortcut */}
      <div className="flex items-center justify-between border-t border-[var(--border-divider)] bg-[var(--bg-elevated)]/40 px-5 py-3">
        <span className="text-[0.8125rem] text-[var(--text-muted)]">
          所有诊断均已持久化至本地 SQLite，断线重连自动对账
        </span>
        <Button
          variant="subtle"
          size="xs"
          icon={<ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />}
          onClick={() => {
            onOpenChange(false);
            openLibrarySpace("import");
          }}
        >
          前往资料管理
        </Button>
      </div>
    </dialog>
  );
};
