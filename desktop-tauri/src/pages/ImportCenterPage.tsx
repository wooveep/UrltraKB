import React, { useMemo, useState } from "react";
import * as Tabs from "@radix-ui/react-tabs";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  Check,
  FileText,
  FolderOpen,
  Globe,
  HeartPulse,
  Play,
  Radar,
  RefreshCw,
  Square,
  UploadCloud,
  X,
} from "lucide-react";
import { apiClient } from "../api/client";
import { pickImportPaths } from "../api/tauriBridge";
import type { PipelineStage, ValidationMode } from "../api/types";
import { DiagnosticInspector } from "../components/DiagnosticInspector";
import { Badge, Button, Card, CardHeader, EmptyState } from "../components/ui";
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
    pushToast,
  } = useAppStore();

  const [sourceTab, setSourceTab] = useState<"local" | "urls" | "watch">("local");
  const [dragOver, setDragOver] = useState(false);
  const [pendingPaths, setPendingPaths] = useState<string[]>([]);
  const [urlInput, setUrlInput] = useState("");
  const [validationMode, setValidationMode] = useState<ValidationMode>("lenient");
  const [submitting, setSubmitting] = useState(false);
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
      pushToast({ title: "请先在顶部栏选择一个知识库", tone: "warning" });
      return;
    }
    const urls = urlInput
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter((s) => s.startsWith("http://") || s.startsWith("https://"));

    if (pendingPaths.length === 0 && urls.length === 0) {
      pushToast({ title: "请添加至少一个本地文件/目录或有效 HTTP(S) URL", tone: "warning" });
      return;
    }

    setSubmitting(true);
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
      pushToast({
        title: `导入任务已提交（共 ${res.submitted_count} 项）`,
        description: `任务 ID：${res.task_id}`,
        tone: "success",
      });
      void tasksQuery.refetch();
    } catch (err) {
      pushToast({
        title: "提交导入任务失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setSubmitting(false);
    }
  };

  const handleStopTask = async (taskId: string) => {
    try {
      await apiClient.stopRuntimeTask(taskId);
      pushToast({ title: `已发送停止指令至任务 ${taskId}`, tone: "info" });
      void tasksQuery.refetch();
    } catch (err) {
      pushToast({
        title: "停止任务失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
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
      pushToast({
        title: `已提交 ${ids.length} 篇文档断点补跑`,
        description: `任务 ID：${lastTaskId}`,
        tone: "success",
      });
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

  const handleRetrySinglePage = async (sourceId: string, pagePath: string) => {
    if (!activeKb) return;
    setRetryingKey(`page:${sourceId}:${pagePath}`);
    try {
      const res = await apiClient.retrySourcePages(sourceId, {
        kb: activeKb,
        page_paths: [pagePath],
      });
      upsertTask(res.task);
      pushToast({ title: `已触发单页补跑：${pagePath}`, tone: "success" });
    } catch (err) {
      pushToast({
        title: "单页重试失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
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

  const handleRefreshSourceDiagnostics = async (sourceId: string) => {
    if (!activeKb) return;
    try {
      const diag = await apiClient.getSourceDiagnostics(sourceId, activeKb);
      upsertSourceDiagnostics(diag);
    } catch {
      // Best-effort sync
    }
  };

  const handleToggleWatch = async () => {
    if (!activeKb) return;
    try {
      if (watchQuery.data?.active) {
        await apiClient.stopWatch(activeKb);
        pushToast({ title: "已停止目录自动监听", tone: "info" });
      } else {
        await apiClient.startWatch(activeKb);
        pushToast({ title: "已启动 raw/ 目录自动监听", tone: "success" });
      }
      void watchQuery.refetch();
    } catch (err) {
      pushToast({
        title: "切换监听状态失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    }
  };

  const selectedCount = Object.values(selectedRetrySources).filter(Boolean).length;
  const parsedUrlCount = useMemo(
    () =>
      urlInput
        .split(/\r?\n/)
        .map((s) => s.trim())
        .filter((s) => s.startsWith("http://") || s.startsWith("https://")).length,
    [urlInput],
  );

  return (
    <div className="mx-auto max-w-6xl space-y-5">
      {/* Header + Live Heartbeat & Token Telemetry Pill */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-[var(--text-primary)]">
            导入中心
          </h1>
          <p className="mt-1 text-xs text-[var(--text-muted)]">
            零拷贝本地路径/目录直导 + 批量 URL 抓取 · 单文档故障隔离与持久化诊断对账
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-1.5 text-[11px]">
          <span className="inline-flex items-center gap-1.5 text-[var(--text-secondary)]">
            <HeartPulse
              className="h-3.5 w-3.5 text-[var(--status-repaired)]"
              aria-hidden="true"
            />
            <span>
              心跳：{lastHeartbeatAt ? new Date(lastHeartbeatAt).toLocaleTimeString() : "等待事件"}
            </span>
          </span>
          <span className="h-3 w-px bg-[var(--border-subtle)]" aria-hidden="true" />
          <span className="font-mono text-[var(--text-muted)] tabular-nums">
            {liveUsage.prompt_tokens.toLocaleString()} in /{" "}
            {liveUsage.completion_tokens.toLocaleString()} out · {liveUsage.calls} calls
          </span>
        </div>
      </div>

      {/* Unified Tactile Import Card */}
      <Card padding="none" className="overflow-hidden">
        <Tabs.Root
          value={sourceTab}
          onValueChange={(v) => setSourceTab(v as "local" | "urls" | "watch")}
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-elevated)]/45 px-4 py-2.5">
            <Tabs.List className="inline-flex rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-0.5 text-xs">
              <Tabs.Trigger
                value="local"
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-md px-3 py-1.5 font-medium text-[var(--text-secondary)] transition-colors data-[state=active]:bg-[var(--accent-soft)] data-[state=active]:text-[var(--accent)]"
              >
                <UploadCloud className="h-3.5 w-3.5" aria-hidden="true" />
                本地文件 / 目录
                {pendingPaths.length > 0 && (
                  <span className="rounded-full bg-[var(--accent)] px-1.5 py-0.2 text-[10px] text-[var(--accent-ink)] tabular-nums">
                    {pendingPaths.length}
                  </span>
                )}
              </Tabs.Trigger>
              <Tabs.Trigger
                value="urls"
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-md px-3 py-1.5 font-medium text-[var(--text-secondary)] transition-colors data-[state=active]:bg-[var(--accent-soft)] data-[state=active]:text-[var(--accent)]"
              >
                <Globe className="h-3.5 w-3.5" aria-hidden="true" />
                批量 URL
                {parsedUrlCount > 0 && (
                  <span className="rounded-full bg-[var(--accent)] px-1.5 py-0.2 text-[10px] text-[var(--accent-ink)] tabular-nums">
                    {parsedUrlCount}
                  </span>
                )}
              </Tabs.Trigger>
              <Tabs.Trigger
                value="watch"
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-md px-3 py-1.5 font-medium text-[var(--text-secondary)] transition-colors data-[state=active]:bg-[var(--accent-soft)] data-[state=active]:text-[var(--accent)]"
              >
                <Radar className="h-3.5 w-3.5" aria-hidden="true" />
                目录监听
                {watchQuery.data?.active && (
                  <span
                    className="h-1.5 w-1.5 rounded-full bg-[var(--status-repaired)]"
                    aria-hidden="true"
                  />
                )}
              </Tabs.Trigger>
            </Tabs.List>

            {sourceTab !== "watch" && (
              <div className="flex flex-wrap items-center gap-2">
                <label htmlFor="import-validation-mode" className="text-[11px] text-[var(--text-muted)]">
                  本次校验：
                </label>
                <select
                  id="import-validation-mode"
                  value={validationMode}
                  onChange={(e) => setValidationMode(e.target.value as ValidationMode)}
                  className="h-8 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-surface)] px-2.5 text-xs text-[var(--text-primary)]"
                >
                  <option value="lenient">宽松容错 (lenient · 推荐)</option>
                  <option value="strict">严格审计 (strict)</option>
                </select>

                <Button
                  variant="primary"
                  size="sm"
                  loading={submitting}
                  icon={<Play className="h-3.5 w-3.5" aria-hidden="true" />}
                  onClick={() => void handleSubmitImport()}
                >
                  {submitting ? "提交中..." : "开始导入"}
                </Button>
              </div>
            )}
          </div>

          <Tabs.Content value="local" className="p-4">
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragOver(false);
                const added: string[] = [];
                for (const file of Array.from(e.dataTransfer.files)) {
                  const p = (file as File & { path?: string }).path;
                  if (p) added.push(p);
                }
                if (added.length > 0) {
                  setPendingPaths((prev) => Array.from(new Set([...prev, ...added])));
                }
              }}
              className={`rounded-xl border-2 border-dashed p-5 transition-all duration-150 ${
                dragOver
                  ? "scale-[1.004] border-[var(--accent)] bg-[var(--accent-soft)]/60"
                  : "border-[var(--border-strong)] bg-[var(--bg-elevated)]/35 hover:border-[var(--accent-border)]"
              }`}
            >
              <div className="flex flex-col items-center justify-center text-center">
                <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--accent)] shadow-2xs">
                  <UploadCloud className="h-5 w-5" aria-hidden="true" />
                </div>
                <p className="mt-2.5 text-xs font-medium text-[var(--text-primary)]">
                  将 PDF / Markdown / Office 文档或整个文件夹拖放到此处
                </p>
                <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                  支持零拷贝绝对路径直导，可与批量 URL 同时提交至同一任务批次
                </p>
                <div className="mt-3.5 flex flex-wrap justify-center gap-2">
                  <Button
                    variant="secondary"
                    size="xs"
                    icon={<FileText className="h-3.5 w-3.5" aria-hidden="true" />}
                    onClick={() => void handlePickFiles(false)}
                  >
                    原生选择文件
                  </Button>
                  <Button
                    variant="secondary"
                    size="xs"
                    icon={<FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />}
                    onClick={() => void handlePickFiles(true)}
                  >
                    原生选择目录
                  </Button>
                </div>
              </div>

              {pendingPaths.length > 0 && (
                <div className="mt-4 border-t border-[var(--border-subtle)] pt-3">
                  <div className="mb-2 flex items-center justify-between text-[11px] text-[var(--text-muted)]">
                    <span className="tabular-nums">待导入队列（{pendingPaths.length} 项）</span>
                    <button
                      type="button"
                      onClick={() => setPendingPaths([])}
                      className="cursor-pointer text-[var(--status-error)] hover:underline"
                    >
                      清空队列
                    </button>
                  </div>
                  <ul className="max-h-36 space-y-1 overflow-y-auto">
                    {pendingPaths.map((p) => (
                      <li
                        key={p}
                        className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 py-1.5 font-mono text-[11px]"
                      >
                        <span className="truncate text-[var(--text-primary)]">{p}</span>
                        <button
                          type="button"
                          onClick={() => setPendingPaths((prev) => prev.filter((x) => x !== p))}
                          aria-label={`移除 ${p}`}
                          className="inline-flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded text-[var(--text-muted)] hover:bg-[var(--status-error-soft)] hover:text-[var(--status-error)]"
                        >
                          <X className="h-3 w-3" aria-hidden="true" />
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </Tabs.Content>

          <Tabs.Content value="urls" className="p-4">
            <label
              htmlFor="import-batch-urls"
              className="mb-1.5 block text-xs font-medium text-[var(--text-primary)]"
            >
              批量网页 / 远端 PDF 地址（每行一个 URL）
            </label>
            <textarea
              id="import-batch-urls"
              rows={5}
              value={urlInput}
              onChange={(e) => setUrlInput(e.target.value)}
              placeholder={"https://example.com/technical-article\nhttps://arxiv.org/pdf/2401.00001.pdf"}
              className="w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-canvas)] p-3 font-mono text-xs leading-relaxed text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
          </Tabs.Content>

          <Tabs.Content value="watch" className="p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                  目录自动监听（NativeWatch）
                </h2>
                <p className="mt-1 text-xs text-[var(--text-muted)]">
                  持续监控知识库 <code className="font-mono">raw/</code>{" "}
                  目录的新增与修改文件，防抖后自动入队增量编译。
                </p>
              </div>
              <Button
                variant={watchQuery.data?.active ? "danger" : "primary"}
                size="sm"
                disabled={!activeKb}
                onClick={() => void handleToggleWatch()}
              >
                {watchQuery.data?.active ? "停止监听" : "启动监听"}
              </Button>
            </div>
            <div className="mt-4 flex flex-wrap items-center gap-4 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/50 px-4 py-3 text-xs">
              <Badge tone={watchQuery.data?.active ? "repaired" : "neutral"} dot>
                {watchQuery.data?.active ? "监听运行中" : "未启动"}
              </Badge>
              <span className="truncate font-mono text-[11px] text-[var(--text-muted)]">
                监听路径：{watchQuery.data?.raw_dir || "—"}
              </span>
            </div>
          </Tabs.Content>
        </Tabs.Root>
      </Card>

      {/* Active Task Pipeline & 6-Stage Progress */}
      <Card padding="md" className="space-y-4">
        <CardHeader
          title={
            <span className="flex items-center gap-2">
              <span>任务流水线与 6 阶段进度</span>
              {currentTask && (
                <Badge
                  tone={
                    currentTask.status === "running"
                      ? "accent"
                      : currentTask.status === "failed"
                        ? "error"
                        : currentTask.status === "partial"
                          ? "deferred"
                          : "repaired"
                  }
                >
                  {currentTask.task_id} · {currentTask.status}
                </Badge>
              )}
            </span>
          }
          subtitle="每个文档独立走过 获取 → 解析 → 索引 → 摘要 → 衍生页 → 发布，互不阻塞"
          icon={<Activity className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
          actions={
            <>
              {selectedCount > 0 && (
                <Button
                  variant="primary"
                  size="xs"
                  loading={retryingKey === "batch"}
                  icon={<RefreshCw className="h-3 w-3" aria-hidden="true" />}
                  onClick={() => void handleRetrySelectedSources()}
                >
                  重试已选 ({selectedCount})
                </Button>
              )}
              {currentTask && currentTask.status === "running" && (
                <Button
                  variant="danger"
                  size="xs"
                  icon={<Square className="h-3 w-3" aria-hidden="true" />}
                  onClick={() => void handleStopTask(currentTask.task_id)}
                >
                  停止批次
                </Button>
              )}
            </>
          }
        />

        {/* Multi-task history switcher pills */}
        {allTasks.length > 1 && (
          <div className="flex flex-wrap items-center gap-1.5 border-b border-[var(--border-subtle)] pb-3">
            {allTasks.slice(0, 6).map((t) => {
              const active = currentTask?.task_id === t.task_id;
              return (
                <button
                  key={t.task_id}
                  type="button"
                  onClick={() => setActiveTaskId(t.task_id)}
                  className={`inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[11px] transition-colors ${
                    active
                      ? "border-[var(--accent-border)] bg-[var(--accent-soft)] font-medium text-[var(--accent)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <span>{t.task_id}</span>
                  <span className="text-[10px] opacity-80">{t.status}</span>
                </button>
              );
            })}
          </div>
        )}

        {!currentTask || currentTask.units.length === 0 ? (
          <EmptyState
            icon={<Activity className="h-5 w-5" aria-hidden="true" />}
            title="暂无运行中或已记录的导入任务"
            description="在上方拖放本地文件、目录或输入批量 URL 后，此处将实时展示逐文档 6 阶段可视化进度条与可折叠容错诊断检视器。"
          />
        ) : (
          <div className="space-y-3">
            {currentTask.units.map((unit) => {
              const persisted = diagnosticsBySource[unit.source_id];
              const mergedDiags = persisted?.diagnostics ?? unit.diagnostics;
              const mergedDeferred = persisted?.deferred_pages ?? unit.deferred_pages;
              const stageIdx = unit.stage ? STAGE_ORDER.indexOf(unit.stage) : -1;
              const expanded =
                expandedSourceId === unit.source_id ||
                mergedDiags.length > 0 ||
                mergedDeferred.length > 0;
              const canSelectForRetry =
                unit.status === "FAILED" ||
                unit.status === "PARTIAL_PUBLISHED" ||
                mergedDeferred.length > 0;
              const isSucceeded =
                unit.status === "SUCCEEDED" || unit.status === "SUCCEEDED_WITH_WARNINGS";
              const isFailed = unit.status === "FAILED";

              return (
                <div
                  key={unit.source_id}
                  className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/35 p-4"
                >
                  {/* Unit Header */}
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-2.5">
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
                          className="h-3.5 w-3.5 cursor-pointer rounded"
                        />
                      )}
                      <span className="truncate text-xs font-semibold text-[var(--text-primary)]">
                        {unit.name}
                      </span>
                      <Badge
                        tone={
                          isFailed
                            ? "error"
                            : unit.status === "PARTIAL_PUBLISHED"
                              ? "deferred"
                              : unit.status === "SUCCEEDED_WITH_WARNINGS"
                                ? "warning"
                                : isSucceeded
                                  ? "repaired"
                                  : "accent"
                        }
                        dot
                      >
                        {unit.status}
                      </Badge>
                      {unit.progress && (
                        <span className="font-mono text-[11px] text-[var(--text-muted)] tabular-nums">
                          {unit.progress.current}
                          {unit.progress.total ? `/${unit.progress.total}` : ""}{" "}
                          {unit.progress.unit}
                          {unit.progress.percent != null
                            ? ` (${Math.round(unit.progress.percent)}%)`
                            : ""}
                        </span>
                      )}
                    </div>

                    <button
                      type="button"
                      onClick={() => {
                        setExpandedSourceId(
                          expandedSourceId === unit.source_id ? null : unit.source_id,
                        );
                        void handleRefreshSourceDiagnostics(unit.source_id);
                      }}
                      className="cursor-pointer text-xs font-medium text-[var(--accent)] hover:underline"
                    >
                      {expanded ? "收起诊断" : "查看诊断"}
                    </button>
                  </div>

                  {/* 6-Stage Visual Stepper */}
                  <div
                    className="mt-3.5 grid grid-cols-6 gap-2"
                    role="list"
                    aria-label={`${unit.name} 6 阶段进度`}
                  >
                    {STAGE_ORDER.map((st, idx) => {
                      const done = isSucceeded || (stageIdx >= 0 && idx < stageIdx);
                      const current = idx === stageIdx && unit.status === "RUNNING";
                      const failedHere = isFailed && idx === Math.max(0, stageIdx);
                      return (
                        <div key={st} role="listitem" className="space-y-1.5">
                          <div className="flex items-center gap-1.5">
                            <span
                              className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[9px] font-bold tabular-nums ${
                                failedHere
                                  ? "bg-[var(--status-error)] text-white"
                                  : done
                                    ? "bg-[var(--status-repaired)] text-white"
                                    : current
                                      ? "bg-[var(--accent)] text-[var(--accent-ink)] ukb-motion-progress"
                                      : "bg-[var(--border-subtle)] text-[var(--text-muted)]"
                              }`}
                            >
                              {done ? <Check className="h-2.5 w-2.5" aria-hidden="true" /> : idx + 1}
                            </span>
                            <div
                              className={`h-1.5 flex-1 rounded-full ${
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
                            className={`text-[10px] font-medium ${
                              current
                                ? "text-[var(--accent)]"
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

                  {expanded && (
                    <div className="mt-3.5">
                      <DiagnosticInspector
                        sourceId={unit.source_id}
                        sourceName={unit.name}
                        diagnostics={mergedDiags}
                        deferredPages={mergedDeferred}
                        retryingKey={retryingKey}
                        collapsible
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
      </Card>
    </div>
  );
};
