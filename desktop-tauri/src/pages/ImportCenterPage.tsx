import React, { useMemo, useState } from "react";
import * as Tabs from "@radix-ui/react-tabs";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  FolderOpen,
  Globe,
  HeartPulse,
  Play,
  RefreshCw,
  Square,
  UploadCloud,
} from "lucide-react";
import { apiClient } from "../api/client";
import { pickImportPaths } from "../api/tauriBridge";
import type { PipelineStage, ValidationMode } from "../api/types";
import { DiagnosticInspector } from "../components/DiagnosticInspector";
import { useAppStore } from "../store/useAppStore";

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

export const ImportCenterPage: React.FC = () => {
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
    setActiveNav,
  } = useAppStore();

  const [pendingPaths, setPendingPaths] = useState<string[]>([]);
  const [urlInput, setUrlInput] = useState("");
  const [validationMode, setValidationMode] = useState<ValidationMode>("lenient");
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [selectedRetrySources, setSelectedRetrySources] = useState<Record<string, boolean>>({});
  const [retryingKey, setRetryingKey] = useState<string | null>(null);
  const [expandedSourceId, setExpandedSourceId] = useState<string | null>(null);

  const tasksQuery = useQuery({
    queryKey: ["runtime-tasks", activeKb],
    queryFn: async () => {
      const res = await apiClient.listRuntimeTasks(activeKb || undefined);
      for (const t of res.tasks) upsertTask(t);
      return res.tasks;
    },
    enabled: Boolean(activeKb),
    retry: false,
  });

  const watchQuery = useQuery({
    queryKey: ["watch-status", activeKb],
    queryFn: () => apiClient.getWatchStatus(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const allTasks = useMemo(() => {
    const list = Object.values(tasksById);
    return list.sort((a, b) => (b.updated_at || "").localeCompare(a.updated_at || ""));
  }, [tasksById]);

  const currentTask = activeTaskId ? tasksById[activeTaskId] : allTasks[0];

  const handlePickFiles = async (directories: boolean) => {
    const picked = await pickImportPaths(directories);
    if (picked.length > 0) {
      setPendingPaths((prev) => Array.from(new Set([...prev, ...picked])));
    }
  };

  const handleSubmitImport = async () => {
    if (!activeKb) {
      setFeedback("请先在顶部栏选择一个知识库。");
      return;
    }
    const urls = urlInput
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter((s) => s.startsWith("http://") || s.startsWith("https://"));

    if (pendingPaths.length === 0 && urls.length === 0) {
      setFeedback("请添加至少一个本地文件/目录路径或 HTTP(S) URL。");
      return;
    }

    setSubmitting(true);
    setFeedback(null);
    try {
      const res = await apiClient.importLocal({
        kb: activeKb,
        paths: pendingPaths.length > 0 ? pendingPaths : undefined,
        urls: urls.length > 0 ? urls : undefined,
        recursive: true,
        validation_mode: validationMode,
      });
      upsertTask(res.task);
      setActiveTaskId(res.task_id);
      setPendingPaths([]);
      setUrlInput("");
      setFeedback(`已提交导入任务 ${res.task_id}（共 ${res.submitted_count} 项）。`);
      void tasksQuery.refetch();
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "提交导入任务失败");
    } finally {
      setSubmitting(false);
    }
  };

  const handleStopTask = async (taskId: string) => {
    try {
      await apiClient.stopRuntimeTask(taskId);
      setFeedback(`已发送停止指令至任务 ${taskId}`);
      void tasksQuery.refetch();
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "停止任务失败");
    }
  };

  const handleRetrySelectedSources = async () => {
    if (!currentTask || !activeKb) return;
    const ids = Object.entries(selectedRetrySources)
      .filter(([, checked]) => checked)
      .map(([id]) => id);
    if (ids.length === 0) return;

    setRetryingKey("batch");
    try {
      let lastTaskId = currentTask.task_id;
      for (const sid of ids) {
        const res = await apiClient.retrySourcePages(sid, { kb: activeKb });
        upsertTask(res.task);
        lastTaskId = res.task_id;
      }
      setActiveTaskId(lastTaskId);
      setSelectedRetrySources({});
      setFeedback(`已重新提交 ${ids.length} 篇文档进行断点补跑（任务 ${lastTaskId}）。`);
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "批量重试失败");
    } finally {
      setRetryingKey(null);
    }
  };

  const handleRetrySinglePage = async (sourceId: string, pagePath: string) => {
    if (!activeKb) return;
    setRetryingKey(`page:${sourceId}:${pagePath}`);
    try {
      const res = await apiClient.retrySourcePages(sourceId, {
        kb: activeKb,
        page_paths: [pagePath],
      });
      upsertTask(res.task);
      setFeedback(`已触发衍生页 ${pagePath} 单页补跑（任务 ${res.task_id}）。`);
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "单页重试失败");
    } finally {
      setRetryingKey(null);
    }
  };

  const handleRetrySingleSource = async (sourceId: string) => {
    if (!activeKb) return;
    setRetryingKey(`source:${sourceId}`);
    try {
      const res = await apiClient.retrySourcePages(sourceId, {
        kb: activeKb,
        full_source: true,
      });
      upsertTask(res.task);
      setActiveTaskId(res.task_id);
      setFeedback(`已触发文档 ${sourceId} 重试（任务 ${res.task_id}）。`);
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "文档重试失败");
    } finally {
      setRetryingKey(null);
    }
  };

  const handleRefreshSourceDiagnostics = async (sourceId: string) => {
    if (!activeKb) return;
    try {
      const diag = await apiClient.getSourceDiagnostics(sourceId, activeKb);
      upsertSourceDiagnostics(diag);
    } catch {
      // Ignore if backend route not yet available.
    }
  };

  const handleToggleWatch = async () => {
    if (!activeKb) return;
    if (watchQuery.data?.active) {
      await apiClient.stopWatch(activeKb);
    } else {
      await apiClient.startWatch(activeKb);
    }
    void watchQuery.refetch();
  };

  const selectedCount = Object.values(selectedRetrySources).filter(Boolean).length;

  return (
    <div className="mx-auto max-w-6xl space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight">容错导入任务中心</h1>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            零拷贝本地路径/目录直导 + 批量 URL 抓取 · 单文档故障隔离 + 实时 SSE 与持久化诊断对账
          </p>
        </div>

        {/* Heartbeat & Token Usage Telemetry */}
        <div className="flex items-center gap-3 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs dark:border-slate-800 dark:bg-slate-900/70">
          <div className="flex items-center gap-1.5 text-slate-600 dark:text-slate-300">
            <HeartPulse className="h-3.5 w-3.5 text-emerald-500" />
            <span>
              心跳：
              {lastHeartbeatAt ? new Date(lastHeartbeatAt).toLocaleTimeString() : "等待事件"}
            </span>
          </div>
          <div className="h-3.5 w-px bg-slate-200 dark:bg-slate-700" />
          <div className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
            Tokens: {liveUsage.prompt_tokens.toLocaleString()} in /{" "}
            {liveUsage.completion_tokens.toLocaleString()} out · {liveUsage.calls} calls
          </div>
        </div>
      </div>

      <Tabs.Root defaultValue="ingest" className="space-y-4">
        <Tabs.List className="inline-flex rounded-xl border border-slate-200 bg-slate-100 p-1 text-xs dark:border-slate-800 dark:bg-slate-900">
          <Tabs.Trigger
            value="ingest"
            className="rounded-lg px-3.5 py-1.5 font-medium text-slate-600 data-[state=active]:bg-white data-[state=active]:text-slate-900 data-[state=active]:shadow-2xs dark:text-slate-400 dark:data-[state=active]:bg-slate-800 dark:data-[state=active]:text-white"
          >
            导入与进度诊断
          </Tabs.Trigger>
          <Tabs.Trigger
            value="watch"
            className="rounded-lg px-3.5 py-1.5 font-medium text-slate-600 data-[state=active]:bg-white data-[state=active]:text-slate-900 data-[state=active]:shadow-2xs dark:text-slate-400 dark:data-[state=active]:bg-slate-800 dark:data-[state=active]:text-white"
          >
            目录自动监听 (NativeWatch)
          </Tabs.Trigger>
        </Tabs.List>

        <Tabs.Content value="ingest" className="space-y-4">
          {/* Submission Panel */}
          <div className="grid grid-cols-1 gap-4 rounded-xl border border-slate-200 bg-white p-4 lg:grid-cols-2 dark:border-slate-800 dark:bg-slate-900/70">
            {/* Local Paths */}
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold">1. 本地文件 / 目录（零拷贝直导）</span>
                <div className="flex gap-1.5">
                  <button
                    type="button"
                    onClick={() => void handlePickFiles(false)}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-2.5 py-1 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    <UploadCloud className="h-3.5 w-3.5" />
                    选择文件
                  </button>
                  <button
                    type="button"
                    onClick={() => void handlePickFiles(true)}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-2.5 py-1 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    <FolderOpen className="h-3.5 w-3.5" />
                    选择目录
                  </button>
                </div>
              </div>

              <div
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => {
                  e.preventDefault();
                  const added: string[] = [];
                  for (const file of Array.from(e.dataTransfer.files)) {
                    const p = (file as File & { path?: string }).path;
                    if (p) added.push(p);
                  }
                  if (added.length > 0) {
                    setPendingPaths((prev) => Array.from(new Set([...prev, ...added])));
                  }
                }}
                className="min-h-24 rounded-lg border border-dashed border-slate-300 bg-slate-50/70 p-2.5 text-xs dark:border-slate-700 dark:bg-slate-950/40"
              >
                {pendingPaths.length === 0 ? (
                  <div className="flex h-20 items-center justify-center text-slate-400">
                    将文件或文件夹拖放到此处，或点击上方按钮原生选择
                  </div>
                ) : (
                  <ul className="space-y-1">
                    {pendingPaths.map((p) => (
                      <li
                        key={p}
                        className="flex items-center justify-between gap-2 rounded bg-white px-2 py-1 font-mono text-[11px] dark:bg-slate-900"
                      >
                        <span className="truncate">{p}</span>
                        <button
                          type="button"
                          onClick={() => setPendingPaths((prev) => prev.filter((x) => x !== p))}
                          className="text-rose-500 hover:underline"
                        >
                          移除
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>

            {/* Batch URLs + Policy */}
            <div className="flex flex-col justify-between space-y-2.5">
              <div>
                <label className="mb-1 flex items-center gap-1.5 text-xs font-semibold">
                  <Globe className="h-3.5 w-3.5 text-sky-500" />
                  2. 批量 URL 导入（每行一个，支持 HTML / PDF / 任意支持扩展名）
                </label>
                <textarea
                  rows={4}
                  value={urlInput}
                  onChange={(e) => setUrlInput(e.target.value)}
                  placeholder={"https://example.com/article\nhttps://arxiv.org/pdf/2401.00001.pdf"}
                  className="w-full rounded-lg border border-slate-300 bg-transparent p-2.5 font-mono text-xs outline-none focus:border-sky-500 dark:border-slate-700"
                />
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-xs">
                  <span className="text-slate-500">本次严格度：</span>
                  <select
                    value={validationMode}
                    onChange={(e) => setValidationMode(e.target.value as ValidationMode)}
                    className="rounded-lg border border-slate-300 bg-transparent px-2 py-1 text-xs dark:border-slate-700"
                  >
                    <option value="lenient">宽松容错 (lenient · 推荐)</option>
                    <option value="strict">严格审计 (strict)</option>
                  </select>
                </div>

                <button
                  type="button"
                  onClick={() => void handleSubmitImport()}
                  disabled={submitting}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-4 py-2 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50"
                >
                  <Play className="h-3.5 w-3.5" />
                  {submitting ? "提交中..." : "开始导入"}
                </button>
              </div>
            </div>
          </div>

          {feedback && (
            <div className="rounded-lg border border-sky-500/30 bg-sky-500/10 px-3.5 py-2 text-xs text-sky-800 dark:text-sky-200">
              {feedback}
            </div>
          )}

          {/* Active Task Pipeline & Per-Document Progress */}
          <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900/70">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Activity className="h-4 w-4 text-sky-500" />
                <h2 className="text-sm font-semibold">任务流水线与单文档进度</h2>
                {currentTask && (
                  <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                    {currentTask.task_id} · {currentTask.status}
                  </span>
                )}
              </div>

              <div className="flex items-center gap-2">
                {selectedCount > 0 && (
                  <button
                    type="button"
                    onClick={() => void handleRetrySelectedSources()}
                    disabled={retryingKey === "batch"}
                    className="inline-flex items-center gap-1 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-500"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    重试已选 ({selectedCount})
                  </button>
                )}
                {currentTask && currentTask.status === "running" && (
                  <button
                    type="button"
                    onClick={() => void handleStopTask(currentTask.task_id)}
                    className="inline-flex items-center gap-1 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-600 hover:bg-rose-500/20 dark:text-rose-300"
                  >
                    <Square className="h-3 w-3" />
                    停止批次
                  </button>
                )}
              </div>
            </div>

            {!currentTask || currentTask.units.length === 0 ? (
              <div className="rounded-lg border border-dashed border-slate-200 py-8 text-center text-xs text-slate-500 dark:border-slate-800">
                当前没有正在运行或已记录的导入任务。提交本地文件、目录或 URL 后，此处将实时展示逐文档 6 阶段进度条与容错诊断。
              </div>
            ) : (
              <div className="space-y-3">
                {currentTask.units.map((unit) => {
                  const persisted = diagnosticsBySource[unit.source_id];
                  const mergedDiags = persisted?.diagnostics ?? unit.diagnostics;
                  const mergedDeferred = persisted?.deferred_pages ?? unit.deferred_pages;
                  const stageIdx = unit.stage ? STAGE_ORDER.indexOf(unit.stage) : -1;
                  const expanded = expandedSourceId === unit.source_id || mergedDiags.length > 0 || mergedDeferred.length > 0;
                  const canSelectForRetry =
                    unit.status === "FAILED" ||
                    unit.status === "PARTIAL_PUBLISHED" ||
                    mergedDeferred.length > 0;

                  return (
                    <div
                      key={unit.source_id}
                      className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 dark:border-slate-800 dark:bg-slate-950/40"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2.5">
                          {canSelectForRetry && (
                            <input
                              type="checkbox"
                              aria-label={`勾选重试 ${unit.name}`}
                              checked={Boolean(selectedRetrySources[unit.source_id])}
                              onChange={(e) =>
                                setSelectedRetrySources((prev) => ({
                                  ...prev,
                                  [unit.source_id]: e.target.checked,
                                }))
                              }
                              className="h-3.5 w-3.5 rounded accent-sky-600"
                            />
                          )}
                          <span className="text-xs font-semibold">{unit.name}</span>
                          <span className="rounded-full bg-slate-200/80 px-2 py-0.5 text-[11px] font-medium text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                            {unit.status}
                          </span>
                          {unit.progress && (
                            <span className="font-mono text-[11px] text-slate-500">
                              {unit.progress.current}
                              {unit.progress.total ? `/${unit.progress.total}` : ""}{" "}
                              {unit.progress.unit}
                              {unit.progress.percent != null
                                ? ` (${Math.round(unit.progress.percent)}%)`
                                : ""}
                            </span>
                          )}
                        </div>

                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => {
                              setExpandedSourceId(
                                expandedSourceId === unit.source_id ? null : unit.source_id,
                              );
                              void handleRefreshSourceDiagnostics(unit.source_id);
                            }}
                            className="text-xs text-sky-600 hover:underline dark:text-sky-400"
                          >
                            {expanded ? "收起诊断" : "查看诊断"}
                          </button>
                        </div>
                      </div>

                      {/* 6-Stage Progress Stepper */}
                      <div className="mt-2.5 grid grid-cols-6 gap-1.5">
                        {STAGE_ORDER.map((st, idx) => {
                          const done =
                            unit.status === "SUCCEEDED" ||
                            unit.status === "SUCCEEDED_WITH_WARNINGS" ||
                            (stageIdx >= 0 && idx < stageIdx);
                          const current = idx === stageIdx && unit.status === "RUNNING";
                          return (
                            <div key={st} className="space-y-1">
                              <div
                                className={`h-1.5 rounded-full ${
                                  done
                                    ? "bg-emerald-500"
                                    : current
                                      ? "animate-pulse bg-sky-500"
                                      : "bg-slate-200 dark:bg-slate-800"
                                }`}
                              />
                              <div className="text-center text-[10px] text-slate-500">
                                {STAGE_CN[st]}
                              </div>
                            </div>
                          );
                        })}
                      </div>

                      {expanded && (
                        <div className="mt-3">
                          <DiagnosticInspector
                            sourceId={unit.source_id}
                            sourceName={unit.name}
                            diagnostics={mergedDiags}
                            deferredPages={mergedDeferred}
                            retryingKey={retryingKey}
                            onRetryPage={(sid, path) => void handleRetrySinglePage(sid, path)}
                            onRetrySource={(sid) => void handleRetrySingleSource(sid)}
                            onNavigateSettings={() => setActiveNav("settings")}
                          />
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </Tabs.Content>

        <Tabs.Content value="watch">
          <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900/70">
            <div className="flex items-center justify-between">
              <div>
                <h2 className="text-sm font-semibold">目录自动监听（NativeWatch）</h2>
                <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                  监听知识库 <code className="font-mono">raw/</code> 目录变更并自动入队增量编译。
                </p>
              </div>
              <button
                type="button"
                disabled={!activeKb}
                onClick={() => void handleToggleWatch()}
                className={`rounded-lg px-4 py-1.5 text-xs font-medium text-white ${
                  watchQuery.data?.active
                    ? "bg-rose-600 hover:bg-rose-500"
                    : "bg-emerald-600 hover:bg-emerald-500"
                }`}
              >
                {watchQuery.data?.active ? "停止监听" : "启动监听"}
              </button>
            </div>

            <div className="rounded-lg bg-slate-50 p-3 text-xs dark:bg-slate-950/50">
              <div>状态：{watchQuery.data?.active ? "运行中" : "未启动"}</div>
              <div className="mt-1 font-mono text-[11px] text-slate-500">
                监听目录：{watchQuery.data?.raw_dir || "—"}
              </div>
            </div>
          </div>
        </Tabs.Content>
      </Tabs.Root>
    </div>
  );
};
