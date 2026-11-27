import React, { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  FileText,
  FolderOpen,
  Globe,
  MessageSquare,
  Play,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
  UploadCloud,
  Wrench,
  X,
} from "lucide-react";
import { apiClient } from "../api/client";
import { currentPendingDeferredPages } from "../api/deferredPages";
import { pickImportPaths } from "../api/tauriBridge";
import type { BatchRemovalPreviewResponse, DocumentItem, ValidationMode } from "../api/types";
import { DiagnosticInspector } from "../components/DiagnosticInspector";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Modal,
  Select,
  getTaskStatusTone,
  type SelectOption,
} from "../components/ui";
import { useAppStore } from "../store/useAppStore";

const VALIDATION_OPTIONS: SelectOption[] = [
  {
    value: "lenient",
    label: "智能容错 (lenient · 推荐)",
    description: "自动修复格式偏差，局部失败转待补队列",
    group: "导入校验策略",
  },
  {
    value: "strict",
    label: "严格审计 (strict)",
    description: "全量 Schema 与双链白名单强校验",
    group: "导入校验策略",
  },
];

export const LibrarySourcesView: React.FC = () => {
  const {
    activeKb,
    preferredValidationMode,
    setPreferredValidationMode,
    tasksById,
    upsertTask,
    setActiveTaskId,
    setTaskDrawerOpen,
    diagnosticsBySource,
    upsertSourceDiagnostics,
    focusContextInChat,
    setActiveNav,
    pushToast,
  } = useAppStore();

  const [importTab, setImportTab] = useState<"local" | "urls">("local");
  const [dragOver, setDragOver] = useState(false);
  const [pendingPaths, setPendingPaths] = useState<string[]>([]);
  const [urlInput, setUrlInput] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const [search, setSearch] = useState("");
  const [expandedDiagId, setExpandedDiagId] = useState<string | null>(null);
  const [retryingKey, setRetryingKey] = useState<string | null>(null);

  // Batch removal preview state
  const [selectedIds, setSelectedIds] = useState<Record<string, boolean>>({});
  const [previewOpen, setPreviewOpen] = useState(false);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [keepRaw, setKeepRaw] = useState(false);
  const [keepEmpty, setKeepEmpty] = useState(false);
  const [preview, setPreview] = useState<BatchRemovalPreviewResponse | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);

  const docsQuery = useQuery({
    queryKey: ["kb-docs", activeKb],
    queryFn: () => apiClient.listDocuments(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const documents = docsQuery.data?.documents ?? [];
  const docIdOf = (doc: DocumentItem) => doc.source_id || doc.hash;

  const filteredDocs = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return documents;
    return documents.filter(
      (d) =>
        d.name.toLowerCase().includes(q) ||
        (d.display_type || d.type).toLowerCase().includes(q),
    );
  }, [documents, search]);

  const selectedSourceIds = useMemo(
    () => documents.map(docIdOf).filter((id) => Boolean(selectedIds[id])),
    [documents, selectedIds],
  );

  const latestTask = useMemo(() => {
    const list = Object.values(tasksById).sort((a, b) =>
      (b.updated_at || "").localeCompare(a.updated_at || ""),
    );
    return list[0] ?? null;
  }, [tasksById]);

  const parsedUrls = useMemo(
    () =>
      urlInput
        .split(/\r?\n/)
        .map((s) => s.trim())
        .filter((s) => s.startsWith("http://") || s.startsWith("https://")),
    [urlInput],
  );

  const handlePick = async (directories: boolean) => {
    const picked = await pickImportPaths(directories);
    if (picked.length > 0) {
      setPendingPaths((prev) => Array.from(new Set([...prev, ...picked])));
    }
  };

  const handleSubmitImport = async () => {
    if (!activeKb) {
      pushToast({ title: "请先选择知识库", tone: "warning" });
      return;
    }
    if (pendingPaths.length === 0 && parsedUrls.length === 0) {
      pushToast({ title: "请先添加本地文件/目录或有效 URL", tone: "warning" });
      return;
    }
    setSubmitting(true);
    try {
      const res = await apiClient.importLocal({
        kb: activeKb,
        paths: pendingPaths.length > 0 ? pendingPaths : undefined,
        urls: parsedUrls.length > 0 ? parsedUrls : undefined,
        recursive: true,
        validation_mode: preferredValidationMode,
      });
      upsertTask(res.task);
      setActiveTaskId(res.task_id);
      setPendingPaths([]);
      setUrlInput("");
      setTaskDrawerOpen(true);
      pushToast({
        title: `已提交导入（${res.submitted_count} 项）`,
        description: `右侧已展开 6 阶段编译与诊断抽屉`,
        tone: "success",
      });
    } catch (err) {
      pushToast({
        title: "提交导入失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setSubmitting(false);
    }
  };

  const handleToggleDiagnostics = async (sourceId: string) => {
    if (expandedDiagId === sourceId) {
      setExpandedDiagId(null);
      return;
    }
    setExpandedDiagId(sourceId);
    if (!activeKb) return;
    try {
      const diag = await apiClient.getSourceDiagnostics(sourceId, activeKb);
      upsertSourceDiagnostics(diag);
    } catch {
      // keep existing diagnostics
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
      setTaskDrawerOpen(true);
      pushToast({ title: `已提交单页补跑：${pagePath}`, tone: "success" });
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
      setTaskDrawerOpen(true);
      pushToast({ title: `已提交文档重试：${sourceId}`, tone: "success" });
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

  const runRemovalPreview = async (opts?: { keepRaw?: boolean; keepEmpty?: boolean }) => {
    if (!activeKb || selectedSourceIds.length === 0) return;
    const nextKeepRaw = opts?.keepRaw ?? keepRaw;
    const nextKeepEmpty = opts?.keepEmpty ?? keepEmpty;
    setPreviewOpen(true);
    setLoadingPreview(true);
    setPreviewError(null);
    try {
      const result = await apiClient.previewBatchRemoval({
        kb: activeKb,
        source_ids: selectedSourceIds,
        keep_raw: nextKeepRaw,
        keep_empty: nextKeepEmpty,
      });
      setPreview(result);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "生成批量移除影响预览失败";
      setPreview(null);
      setPreviewError(msg);
      pushToast({ title: "批量移除预览失败", description: msg, tone: "error" });
    } finally {
      setLoadingPreview(false);
    }
  };

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      {/* Airy Drag & Drop / URL Quick Import Strip */}
      <Card padding="md" className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-1 text-sm">
            <button
              type="button"
              onClick={() => setImportTab("local")}
              className={`inline-flex cursor-pointer items-center gap-1.5 rounded-full px-3.5 py-1 font-medium transition-colors ${
                importTab === "local"
                  ? "bg-[var(--bg-surface)] text-[var(--accent-text-soft)] shadow-[var(--shadow-xs)]"
                  : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              }`}
            >
              <UploadCloud className="h-4 w-4" aria-hidden="true" />
              本地文件 / 目录
            </button>
            <button
              type="button"
              onClick={() => setImportTab("urls")}
              className={`inline-flex cursor-pointer items-center gap-1.5 rounded-full px-3.5 py-1 font-medium transition-colors ${
                importTab === "urls"
                  ? "bg-[var(--bg-surface)] text-[var(--accent-text-soft)] shadow-[var(--shadow-xs)]"
                  : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              }`}
            >
              <Globe className="h-4 w-4" aria-hidden="true" />
              批量 URL
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <div className="w-62">
              <Select
                ariaLabel="本次导入校验模式"
                data-testid="library-validation-mode-select"
                leadingIcon={<ShieldCheck className="h-4 w-4" />}
                value={preferredValidationMode}
                onValueChange={(next) => setPreferredValidationMode(next as ValidationMode)}
                options={VALIDATION_OPTIONS}
              />
            </div>

            <Button
              variant="primary"
              size="sm"
              loading={submitting}
              disabled={!activeKb || (pendingPaths.length === 0 && parsedUrls.length === 0)}
              icon={<Play className="h-4 w-4" aria-hidden="true" />}
              onClick={() => void handleSubmitImport()}
            >
              开始导入
            </Button>
          </div>
        </div>

        {importTab === "local" ? (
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
            className={`ukb-surface-transition flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-dashed px-5 py-4.5 ${
              dragOver
                ? "border-[var(--accent)] bg-[var(--accent-soft)]/55"
                : "border-[var(--border-strong)] bg-[var(--bg-elevated)]/45"
            }`}
          >
            <div className="flex items-center gap-3.5">
              <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-[var(--bg-surface)] text-[var(--accent)] shadow-[var(--shadow-xs)]">
                <UploadCloud className="h-5 w-5" aria-hidden="true" />
              </div>
              <div>
                <div className="text-sm font-semibold text-[var(--text-primary)]">
                  拖放 PDF / Markdown / Office 文档或整个目录到此零拷贝入队
                </div>
                <div className="mt-1 text-[0.8125rem] leading-normal text-[var(--text-muted)]">
                  单文档故障隔离 · 自动修复格式偏差 · 提交后右侧滑出 6 阶段编译抽屉
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                icon={<FileText className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
                onClick={() => void handlePick(false)}
              >
                选择文件
              </Button>
              <Button
                variant="secondary"
                size="sm"
                icon={<FolderOpen className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
                onClick={() => void handlePick(true)}
              >
                选择目录
              </Button>
            </div>
          </div>
        ) : (
          <textarea
            rows={3}
            value={urlInput}
            onChange={(e) => setUrlInput(e.target.value)}
            aria-label="批量网页或 PDF URL"
            placeholder={"每行输入一个网页或远端 PDF 链接：\nhttps://arxiv.org/pdf/2401.00001.pdf"}
            className="ukb-field w-full rounded-2xl p-3.5 font-mono text-[0.84375rem] leading-relaxed text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
          />
        )}

        {pendingPaths.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            {pendingPaths.map((p) => (
              <span
                key={p}
                className="inline-flex max-w-xs items-center gap-1.5 rounded-full bg-[var(--accent-soft)] px-3 py-1 font-mono text-xs font-medium text-[var(--accent-text-soft)]"
              >
                <span className="truncate">{p}</span>
                <button
                  type="button"
                  onClick={() => setPendingPaths((prev) => prev.filter((x) => x !== p))}
                  aria-label={`移除 ${p}`}
                  className="cursor-pointer rounded-full hover:bg-[var(--accent)]/15"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </span>
            ))}
          </div>
        )}
      </Card>

      {/* Latest Live Task Strip -> Opens Right Global Drawer */}
      {latestTask && (
        <button
          type="button"
          onClick={() => {
            setActiveTaskId(latestTask.task_id);
            setTaskDrawerOpen(true);
          }}
          className="ukb-card-interactive ukb-surface-transition flex w-full cursor-pointer flex-wrap items-center justify-between gap-3 rounded-2xl px-5 py-4 text-left"
        >
          <div className="flex items-center gap-3">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent-text-soft)]">
              <Activity className="h-4 w-4" aria-hidden="true" />
            </span>
            <div>
              <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
                <span>最近编译批次：{latestTask.task_id}</span>
                <Badge tone={getTaskStatusTone(latestTask.status)} dot>
                  {latestTask.status}
                </Badge>
              </div>
              <div className="mt-0.5 text-[0.8125rem] text-[var(--text-muted)] tabular-nums">
                共 {latestTask.units.length} 篇文档 · 点击滑出《任务与容错诊断抽屉》查看 6 阶段进度与单页补跑
              </div>
            </div>
          </div>
          <span className="inline-flex items-center gap-1 text-sm font-medium text-[var(--accent-text-soft)]">
            展开抽屉
            <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
          </span>
        </button>
      )}

      {/* Sources Toolbar & Card List */}
      <div className="space-y-3.5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <h2 className="text-base font-semibold tracking-[-0.01em] text-[var(--text-primary)]">
              知识库资料源
            </h2>
            <Badge tone="accent">{documents.length} 篇</Badge>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search
                className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-[var(--text-muted)]"
                aria-hidden="true"
              />
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="筛选资料名称..."
                aria-label="筛选资料名称"
                className="ukb-field min-h-9 w-56 rounded-full pl-9 pr-3 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
              />
            </div>

            <Button
              variant="secondary"
              size="sm"
              icon={<RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />}
              onClick={() => void docsQuery.refetch()}
              disabled={!activeKb}
            >
              刷新
            </Button>

            {selectedSourceIds.length > 0 && (
              <Button
                variant="danger"
                size="sm"
                loading={loadingPreview}
                icon={<Trash2 className="h-3.5 w-3.5" aria-hidden="true" />}
                onClick={() => void runRemovalPreview()}
              >
                批量移除预览 ({selectedSourceIds.length})
              </Button>
            )}
          </div>
        </div>

        {filteredDocs.length === 0 ? (
          <EmptyState
            icon={<FileText className="h-5 w-5" aria-hidden="true" />}
            title={documents.length === 0 ? "当前知识库暂无资料" : "未找到匹配的资料"}
            description="把 PDF / Markdown / Office 拖到上方区域或点击右上角「导入资料」，UltraKB 将自动编译为可溯源 Wiki。"
          />
        ) : (
          <div className="space-y-2.5">
            {filteredDocs.map((doc) => {
              const sid = docIdOf(doc);
              const checked = Boolean(selectedIds[sid]);
              const saved = diagnosticsBySource[sid];
              const diag = saved?.kb === activeKb ? saved : undefined;
              const pending = currentPendingDeferredPages(diag);
              const deferredCount = pending.length;
              const diagCount = diag?.diagnostics.length ?? 0;
              const isExpanded = expandedDiagId === sid;

              return (
                <div key={sid} className="ukb-card rounded-2xl p-4.5 transition-all">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex min-w-0 flex-1 items-center gap-3">
                      <input
                        type="checkbox"
                        checked={checked}
                        aria-label={`选择资料 ${doc.name}`}
                        onChange={(e) =>
                          setSelectedIds((prev) => ({ ...prev, [sid]: e.target.checked }))
                        }
                        className="h-4 w-4 shrink-0 cursor-pointer rounded"
                      />
                      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent-text-soft)]">
                        <FileText className="h-4 w-4" aria-hidden="true" />
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="truncate text-sm font-medium text-[var(--text-primary)]">
                            {doc.name}
                          </span>
                          <Badge tone="neutral">{doc.display_type || doc.type}</Badge>
                          {doc.pages != null && (
                            <span className="font-mono text-[0.8125rem] text-[var(--text-muted)] tabular-nums">
                              {doc.pages} 页
                            </span>
                          )}
                          <Badge tone={doc.status === "FAILED" ? "error" : "repaired"} dot>
                            {doc.status || "已索引"}
                          </Badge>
                          {deferredCount > 0 && (
                            <Badge tone="deferred">待补 {deferredCount} 页</Badge>
                          )}
                        </div>
                        {doc.original_path && (
                          <div className="mt-0.5 truncate font-mono text-xs text-[var(--text-muted)]">
                            {doc.original_path}
                          </div>
                        )}
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-2">
                      <Button
                        variant="subtle"
                        size="xs"
                        icon={<MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />}
                        onClick={() =>
                          focusContextInChat(
                            { id: sid, label: doc.name, kind: "document" },
                            `请总结《${doc.name}》的核心观点与关键结论，并标出页码出处。`,
                          )
                        }
                      >
                        聚焦提问
                      </Button>

                      <Button
                        variant="secondary"
                        size="xs"
                        icon={<Wrench className="h-3.5 w-3.5 text-[var(--text-secondary)]" aria-hidden="true" />}
                        onClick={() => void handleToggleDiagnostics(sid)}
                      >
                        {isExpanded
                          ? "收起诊断"
                          : diagCount + deferredCount > 0
                            ? `诊断 (${diagCount + deferredCount})`
                            : "查看诊断"}
                      </Button>
                    </div>
                  </div>

                  {isExpanded && (
                    <div className="mt-4 border-t border-[var(--border-divider)] pt-4">
                      <DiagnosticInspector
                        kb={activeKb}
                        sourceId={sid}
                        sourceName={doc.name}
                        diagnostics={diag?.diagnostics ?? []}
                        deferredPages={pending}
                        vlmUnknownPages={diag?.vlm_unknown_pages}
                        vlmRevalidationPages={diag?.vlm_revalidation_pages}
                        retryingKey={retryingKey}
                        onRetryPage={(s, p, revision, deferred) =>
                          void handleRetryPage(s, p, revision, deferred)}
                        onRetrySource={(s) => void handleRetrySource(s)}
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

      {/* Batch Removal Impact Preview Modal */}
      <Modal
        open={previewOpen}
        onOpenChange={setPreviewOpen}
        title="批量移除影响范围预览"
        description={`目标知识库：${activeKb} · 已选择 ${selectedSourceIds.length} 篇资料（仅预演影响范围，不会直接删除）`}
        size="md"
      >
        <div className="space-y-4 text-sm">
          <div className="flex flex-wrap items-center gap-4 rounded-xl bg-[var(--bg-elevated)]/65 px-4 py-3">
            <label className="inline-flex cursor-pointer items-center gap-2">
              <input
                type="checkbox"
                checked={keepRaw}
                onChange={(e) => {
                  const next = e.target.checked;
                  setKeepRaw(next);
                  void runRemovalPreview({ keepRaw: next });
                }}
              />
              <span>保留原始文件 (keep_raw)</span>
            </label>
            <label className="inline-flex cursor-pointer items-center gap-2">
              <input
                type="checkbox"
                checked={keepEmpty}
                onChange={(e) => {
                  const next = e.target.checked;
                  setKeepEmpty(next);
                  void runRemovalPreview({ keepEmpty: next });
                }}
              />
              <span>保留无来源空页面 (keep_empty)</span>
            </label>
          </div>

          {loadingPreview ? (
            <div className="py-6 text-center text-[var(--text-muted)]">
              正在计算受影响的 Wiki 页面与引用关系...
            </div>
          ) : previewError ? (
            <div
              role="alert"
              className="ukb-semantic-card ukb-semantic-error rounded-xl p-3.5 text-[var(--status-error)]"
            >
              {previewError}
            </div>
          ) : preview ? (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="accent">待移除资料 {preview.names.length}</Badge>
                <Badge tone="warning">受影响页面 {preview.affected_pages.length}</Badge>
                <Badge tone={preview.lose_all_sources.length > 0 ? "error" : "repaired"}>
                  将失去全部来源 {preview.lose_all_sources.length}
                </Badge>
              </div>
              {preview.lose_all_sources.length > 0 && (
                <div className="ukb-semantic-card ukb-semantic-warning rounded-xl p-3.5">
                  <div className="mb-1.5 flex items-center gap-1.5 font-semibold text-[var(--status-warning)]">
                    <AlertTriangle className="h-4 w-4" aria-hidden="true" />
                    <span>将失去全部来源的页面 ({preview.lose_all_sources.length})</span>
                  </div>
                  <ul className="max-h-28 list-disc space-y-1 overflow-y-auto pl-4 font-mono text-[0.8125rem] text-[var(--text-secondary)]">
                    {preview.lose_all_sources.map((p) => (
                      <li key={p}>{p}</li>
                    ))}
                  </ul>
                </div>
              )}
              {preview.affected_pages.length > 0 && (
                <div className="rounded-xl bg-[var(--bg-elevated)]/60 p-3.5">
                  <div className="mb-1.5 font-semibold text-[var(--text-secondary)]">
                    受影响页面 ({preview.affected_pages.length})
                  </div>
                  <ul className="max-h-32 list-disc space-y-1 overflow-y-auto pl-4 font-mono text-[0.8125rem] text-[var(--text-secondary)]">
                    {preview.affected_pages.map((p) => (
                      <li key={p}>{p}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          ) : null}

          <div className="flex justify-end">
            <Button variant="ghost" size="sm" onClick={() => setPreviewOpen(false)}>
              关闭
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
};
