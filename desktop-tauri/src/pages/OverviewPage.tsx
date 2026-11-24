import React, { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  ArrowUpRight,
  BookOpen,
  CheckCircle2,
  Clock,
  Cpu,
  FileStack,
  FileText,
  FolderUp,
  Layers,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  UploadCloud,
} from "lucide-react";
import { apiClient } from "../api/client";
import { pickImportPaths } from "../api/tauriBridge";
import { Badge, Button, Card, CardHeader, EmptyState, Skeleton } from "../components/ui";
import { useAppStore } from "../store/useAppStore";

interface DeferredEntry {
  sourceId: string;
  sourceName: string;
  pagePath: string;
  reason: string;
}

export const OverviewPage: React.FC = () => {
  const {
    activeKb,
    setActiveNav,
    tasksById,
    upsertTask,
    setActiveTaskId,
    diagnosticsBySource,
    pushToast,
  } = useAppStore();

  const [dragOver, setDragOver] = useState(false);
  const [retryingKey, setRetryingKey] = useState<string | null>(null);

  const statusQuery = useQuery({
    queryKey: ["kb-status", activeKb],
    queryFn: () => apiClient.getStatus(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const configQuery = useQuery({
    queryKey: ["kb-config", activeKb],
    queryFn: () => apiClient.getKbConfig(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const policyQuery = useQuery({
    queryKey: ["validation-policy", activeKb || "global"],
    queryFn: () => apiClient.getValidationSettings(activeKb || undefined),
    retry: false,
  });

  const parsersQuery = useQuery({
    queryKey: ["parsers", activeKb],
    queryFn: () => apiClient.listParserProviders(activeKb || undefined),
    retry: false,
  });

  const deferredEntries = useMemo<DeferredEntry[]>(() => {
    const seen = new Set<string>();
    const list: DeferredEntry[] = [];

    for (const d of Object.values(diagnosticsBySource)) {
      for (const page of d.deferred_pages) {
        const key = `${d.source_id}:${page.page_path}`;
        if (seen.has(key)) continue;
        seen.add(key);
        list.push({
          sourceId: d.source_id,
          sourceName: d.source_name || d.source_id,
          pagePath: page.page_path,
          reason: page.reason_message || page.reason || "等待补跑衍生页",
        });
      }
    }

    for (const t of Object.values(tasksById)) {
      for (const u of t.units) {
        for (const page of u.deferred_pages) {
          const key = `${u.source_id}:${page.page_path}`;
          if (seen.has(key)) continue;
          seen.add(key);
          list.push({
            sourceId: u.source_id,
            sourceName: u.name || u.source_id,
            pagePath: page.page_path,
            reason: page.reason_message || page.reason || "等待补跑衍生页",
          });
        }
      }
    }

    return list;
  }, [diagnosticsBySource, tasksById]);

  const handleQuickImport = async (directories: boolean) => {
    if (!activeKb) {
      pushToast({ title: "请先在顶部选择或新建知识库", tone: "warning" });
      return;
    }
    const paths = await pickImportPaths(directories);
    if (!paths.length) return;
    try {
      const res = await apiClient.importLocal({ kb: activeKb, paths, recursive: directories });
      upsertTask(res.task);
      setActiveTaskId(res.task_id);
      setActiveNav("import");
      pushToast({
        title: `已提交 ${res.submitted_count} 项导入任务`,
        description: `任务 ID：${res.task_id}`,
        tone: "success",
      });
    } catch (err) {
      pushToast({
        title: "提交导入任务失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    }
  };

  const handleDrop = async (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragOver(false);
    if (!activeKb) {
      pushToast({ title: "请先选择或创建知识库后再拖放导入", tone: "warning" });
      return;
    }
    const droppedPaths: string[] = [];
    for (const file of Array.from(e.dataTransfer.files)) {
      const nativePath = (file as File & { path?: string }).path;
      if (nativePath) droppedPaths.push(nativePath);
    }
    if (droppedPaths.length === 0) {
      setActiveNav("import");
      return;
    }
    try {
      const res = await apiClient.importLocal({ kb: activeKb, paths: droppedPaths });
      upsertTask(res.task);
      setActiveTaskId(res.task_id);
      setActiveNav("import");
      pushToast({ title: `已开始导入 ${droppedPaths.length} 个本地项目`, tone: "success" });
    } catch (err) {
      pushToast({
        title: "拖放导入失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    }
  };

  const handleRetryDeferred = async (entry: DeferredEntry) => {
    if (!activeKb) return;
    const key = `${entry.sourceId}:${entry.pagePath}`;
    setRetryingKey(key);
    try {
      const res = await apiClient.retrySourcePages(entry.sourceId, {
        kb: activeKb,
        page_paths: [entry.pagePath],
      });
      upsertTask(res.task);
      setActiveTaskId(res.task_id);
      pushToast({
        title: `已触发单页补跑：${entry.pagePath}`,
        tone: "success",
      });
    } catch (err) {
      pushToast({
        title: "补跑衍生页失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setRetryingKey(null);
    }
  };

  const status = statusQuery.data;
  const dirs = status?.directories ?? {};
  const parsers = parsersQuery.data?.providers ?? [];
  const availableParsers = parsers.filter((p) => p.available || p.health === "available");
  const activeParserId = parsersQuery.data?.active_provider || "builtin_light";
  const validationMode = policyQuery.data?.policy?.mode ?? "lenient";

  return (
    <div className="mx-auto max-w-6xl space-y-5">
      {/* Page Title & Quick Actions */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-[var(--text-primary)]">
            工作台概览
          </h1>
          <p className="mt-1 text-xs text-[var(--text-muted)]">
            {activeKb
              ? `当前知识库：${activeKb} · 最近编译：${status?.last_compile || "尚未记录"}`
              : "尚未选择知识库，请在顶部工作区下拉卡片新建或挂载已有目录。"}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button
            variant="primary"
            size="sm"
            icon={<UploadCloud className="h-3.5 w-3.5" aria-hidden="true" />}
            onClick={() => void handleQuickImport(false)}
          >
            选择文档导入
          </Button>
          <Button
            variant="secondary"
            size="sm"
            icon={<FolderUp className="h-3.5 w-3.5" aria-hidden="true" />}
            onClick={() => void handleQuickImport(true)}
          >
            导入目录
          </Button>
        </div>
      </div>

      {/* Offline / Status Error Banner */}
      {statusQuery.isError && (
        <div
          role="alert"
          className="flex items-center gap-2.5 rounded-xl border border-[var(--status-warning-border)] bg-[var(--status-warning-soft)] px-4 py-3 text-xs text-[var(--status-warning)]"
        >
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>
            无法读取当前知识库状态（{(statusQuery.error as Error).message}）。请确认本地 Sidecar
            已启动，或前往设置检查连接配置。
          </span>
        </div>
      )}

      {/* 4 KPI Metric Cards (Container-Query Responsive Grid) */}
      <div className="ukb-kpi-grid">
        <Card padding="md" interactive>
          <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
            <span>原始资料</span>
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--accent-soft)] text-[var(--accent)]">
              <FileText className="h-3.5 w-3.5" aria-hidden="true" />
            </span>
          </div>
          {statusQuery.isLoading ? (
            <Skeleton className="mt-3 h-7 w-16" />
          ) : (
            <div className="mt-2.5 text-2xl font-bold tracking-tight text-[var(--text-primary)] tabular-nums">
              {(status?.raw_count ?? 0).toLocaleString()}
            </div>
          )}
          <div className="mt-1.5 flex items-center gap-1.5 text-[11px] text-[var(--text-muted)] tabular-nums">
            <span className="h-1.5 w-1.5 rounded-full bg-[var(--accent)]" aria-hidden="true" />
            已索引 {status?.total_indexed ?? 0} 篇
          </div>
        </Card>

        <Card padding="md" interactive>
          <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
            <span>Wiki 概念 / 实体</span>
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--status-repaired-soft)] text-[var(--status-repaired)]">
              <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
            </span>
          </div>
          {statusQuery.isLoading ? (
            <Skeleton className="mt-3 h-7 w-16" />
          ) : (
            <div className="mt-2.5 text-2xl font-bold tracking-tight text-[var(--text-primary)] tabular-nums">
              {((dirs.concepts ?? 0) + (dirs.entities ?? 0)).toLocaleString()}
            </div>
          )}
          <div className="mt-1.5 flex items-center gap-1.5 text-[11px] text-[var(--text-muted)] tabular-nums">
            <span
              className="h-1.5 w-1.5 rounded-full bg-[var(--status-repaired)]"
              aria-hidden="true"
            />
            概念 {dirs.concepts ?? 0} · 实体 {dirs.entities ?? 0}
          </div>
        </Card>

        <Card padding="md" interactive>
          <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
            <span>文档摘要页</span>
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--bg-elevated)] text-[var(--text-secondary)]">
              <Layers className="h-3.5 w-3.5" aria-hidden="true" />
            </span>
          </div>
          {statusQuery.isLoading ? (
            <Skeleton className="mt-3 h-7 w-16" />
          ) : (
            <div className="mt-2.5 text-2xl font-bold tracking-tight text-[var(--text-primary)] tabular-nums">
              {(dirs.summaries ?? 0).toLocaleString()}
            </div>
          )}
          <div className="mt-1.5 truncate text-[11px] text-[var(--text-muted)]">
            最近 Lint：{status?.last_lint || "尚未运行"}
          </div>
        </Card>

        <Card padding="md" interactive>
          <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
            <span>待补全衍生页</span>
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--status-deferred-soft)] text-[var(--status-deferred)]">
              <Clock className="h-3.5 w-3.5" aria-hidden="true" />
            </span>
          </div>
          <div className="mt-2.5 text-2xl font-bold tracking-tight text-[var(--text-primary)] tabular-nums">
            {deferredEntries.length}
          </div>
          <button
            type="button"
            onClick={() => setActiveNav("import")}
            className="mt-1.5 inline-flex cursor-pointer items-center gap-1 text-[11px] font-medium text-[var(--accent)] hover:underline"
          >
            <span>{deferredEntries.length > 0 ? "前往导入中心处理" : "全部衍生页均已完备"}</span>
            <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
          </button>
        </Card>
      </div>

      {/* System Runtime Status Strip */}
      <Card padding="none" className="overflow-hidden">
        <div className="grid grid-cols-1 divide-y divide-[var(--border-subtle)] md:grid-cols-3 md:divide-x md:divide-y-0">
          {/* LLM Status */}
          <button
            type="button"
            onClick={() => setActiveNav("settings")}
            className="flex cursor-pointer items-center justify-between gap-3 px-4 py-3 text-left transition-colors hover:bg-[var(--bg-hover)]"
          >
            <div className="flex min-w-0 items-center gap-2.5">
              <Cpu className="h-4 w-4 shrink-0 text-[var(--accent)]" aria-hidden="true" />
              <div className="min-w-0">
                <div className="text-[11px] text-[var(--text-muted)]">LLM 编译模型</div>
                <div className="truncate font-mono text-xs font-medium text-[var(--text-primary)]">
                  {configQuery.data?.model || "未配置模型"}
                </div>
              </div>
            </div>
            <Badge tone={configQuery.data?.has_api_key ? "repaired" : "warning"} dot>
              {configQuery.data?.has_api_key ? "已连通" : "待配密钥"}
            </Badge>
          </button>

          {/* Parser Provider Status */}
          <button
            type="button"
            onClick={() => setActiveNav("settings")}
            className="flex cursor-pointer items-center justify-between gap-3 px-4 py-3 text-left transition-colors hover:bg-[var(--bg-hover)]"
          >
            <div className="flex min-w-0 items-center gap-2.5">
              <FileStack className="h-4 w-4 shrink-0 text-[var(--status-deferred)]" aria-hidden="true" />
              <div className="min-w-0">
                <div className="text-[11px] text-[var(--text-muted)]">解析器 Provider</div>
                <div className="truncate font-mono text-xs font-medium text-[var(--text-primary)]">
                  {activeParserId}
                </div>
              </div>
            </div>
            <Badge tone="neutral">
              {availableParsers.length > 0 ? `${availableParsers.length} 可用` : "内置轻量层"}
            </Badge>
          </button>

          {/* Validation Mode Status */}
          <button
            type="button"
            onClick={() => setActiveNav("settings")}
            className="flex cursor-pointer items-center justify-between gap-3 px-4 py-3 text-left transition-colors hover:bg-[var(--bg-hover)]"
          >
            <div className="flex min-w-0 items-center gap-2.5">
              <ShieldCheck
                className="h-4 w-4 shrink-0 text-[var(--status-repaired)]"
                aria-hidden="true"
              />
              <div className="min-w-0">
                <div className="text-[11px] text-[var(--text-muted)]">校验严格度策略</div>
                <div className="truncate text-xs font-medium text-[var(--text-primary)]">
                  {validationMode === "lenient" ? "宽松容错（默认推荐）" : "严格审计模式"}
                </div>
              </div>
            </div>
            <Badge tone={validationMode === "lenient" ? "repaired" : "warning"}>
              {validationMode}
            </Badge>
          </button>
        </div>
      </Card>

      {/* Main Grid: Quick Dropzone + Deferred Pages Recovery Queue */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {/* Quick Drag-and-Drop Card */}
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => void handleDrop(e)}
          className={`flex flex-col items-center justify-center rounded-xl border-2 border-dashed p-7 text-center transition-all duration-150 lg:col-span-2 ${
            dragOver
              ? "scale-[1.005] border-[var(--accent)] bg-[var(--accent-soft)]/70"
              : "border-[var(--border-strong)] bg-[var(--bg-surface)] hover:border-[var(--accent-border)]"
          }`}
        >
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]">
            <Sparkles className="h-5 w-5" aria-hidden="true" />
          </div>
          <h2 className="mt-3.5 text-sm font-semibold text-[var(--text-primary)]">
            拖放本地文件或文件夹，零拷贝直导知识库
          </h2>
          <p className="mt-1.5 max-w-md text-xs leading-relaxed text-[var(--text-muted)]">
            默认采用 <strong>宽松容错 (lenient)</strong>{" "}
            流水线：格式偏差自动降级修复，单页失败自动隔离至待补队列，绝不中断整批任务。
          </p>
          <div className="mt-5 flex flex-wrap justify-center gap-2">
            <Button
              variant="primary"
              size="sm"
              icon={<UploadCloud className="h-3.5 w-3.5" aria-hidden="true" />}
              onClick={() => void handleQuickImport(false)}
            >
              挑选文件
            </Button>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => setActiveNav("import")}
            >
              批量 URL 与任务流水线
            </Button>
          </div>
        </div>

        {/* Deferred Pages One-Click Resume Queue */}
        <Card padding="md" className="flex flex-col">
          <CardHeader
            title="待补衍生页续跑清单"
            subtitle="单页异常隔离后可随时一键续跑"
            icon={<Clock className="h-4 w-4 text-[var(--status-deferred)]" aria-hidden="true" />}
            actions={
              deferredEntries.length > 0 ? (
                <Badge tone="deferred">{deferredEntries.length}</Badge>
              ) : undefined
            }
          />

          <div className="mt-3.5 flex-1">
            {deferredEntries.length === 0 ? (
              <EmptyState
                compact
                icon={
                  <CheckCircle2
                    className="h-5 w-5 text-[var(--status-repaired)]"
                    aria-hidden="true"
                  />
                }
                title="暂无待补衍生页"
                description="所有已导入文档的摘要、概念与实体衍生页均处于完整状态。"
              />
            ) : (
              <ul className="space-y-2">
                {deferredEntries.slice(0, 6).map((entry) => {
                  const key = `${entry.sourceId}:${entry.pagePath}`;
                  return (
                    <li
                      key={key}
                      className="flex items-start justify-between gap-2 rounded-lg border border-[var(--status-deferred-border)] bg-[var(--status-deferred-soft)]/50 p-2.5"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="truncate font-mono text-[11px] font-medium text-[var(--text-primary)]">
                          {entry.pagePath}
                        </div>
                        <div className="mt-0.5 truncate text-[10px] text-[var(--text-muted)]">
                          {entry.sourceName} · {entry.reason}
                        </div>
                      </div>
                      <Button
                        variant="subtle"
                        size="xs"
                        loading={retryingKey === key}
                        icon={<RefreshCw className="h-3 w-3" aria-hidden="true" />}
                        onClick={() => void handleRetryDeferred(entry)}
                      >
                        补跑
                      </Button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </Card>
      </div>
    </div>
  );
};
