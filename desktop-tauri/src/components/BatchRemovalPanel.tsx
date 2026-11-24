import React, { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Files, RefreshCw, Trash2 } from "lucide-react";
import { apiClient } from "../api/client";
import type { BatchRemovalPreviewResponse, DocumentItem } from "../api/types";
import { useAppStore } from "../store/useAppStore";
import { Badge, Button, Card, CardHeader, EmptyState, Modal } from "./ui";

export interface BatchRemovalPanelProps {
  kb: string;
}

export const BatchRemovalPanel: React.FC<BatchRemovalPanelProps> = ({ kb }) => {
  const pushToast = useAppStore((s) => s.pushToast);
  const [selectedIds, setSelectedIds] = useState<Record<string, boolean>>({});
  const [previewOpen, setPreviewOpen] = useState(false);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [keepRaw, setKeepRaw] = useState(false);
  const [keepEmpty, setKeepEmpty] = useState(false);
  const [preview, setPreview] = useState<BatchRemovalPreviewResponse | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);

  const docsQuery = useQuery({
    queryKey: ["kb-docs", kb],
    queryFn: () => apiClient.listDocuments(kb),
    enabled: Boolean(kb),
    retry: false,
  });

  const documents = docsQuery.data?.documents ?? [];
  const docIdOf = (doc: DocumentItem) => doc.source_id || doc.hash;

  const selectedSourceIds = useMemo(
    () =>
      documents
        .map(docIdOf)
        .filter((id) => Boolean(selectedIds[id])),
    [documents, selectedIds],
  );

  const runPreview = async (opts?: { keepRaw?: boolean; keepEmpty?: boolean }) => {
    if (!kb || selectedSourceIds.length === 0) return;
    const nextKeepRaw = opts?.keepRaw ?? keepRaw;
    const nextKeepEmpty = opts?.keepEmpty ?? keepEmpty;
    setPreviewOpen(true);
    setLoadingPreview(true);
    setPreviewError(null);
    try {
      const result = await apiClient.previewBatchRemoval({
        kb,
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

  const toggleAll = () => {
    if (selectedSourceIds.length === documents.length) {
      setSelectedIds({});
      return;
    }
    const all: Record<string, boolean> = {};
    for (const doc of documents) {
      all[docIdOf(doc)] = true;
    }
    setSelectedIds(all);
  };

  return (
    <Card padding="md" className="space-y-4">
      <CardHeader
        title="已导入资料与批量移除影响预览"
        subtitle="勾选已入库文档，在执行移除前通过 /api/v1/admin/batch-remove/preview 预览受影响页面与孤立条目"
        icon={<Files className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
        actions={
          <div className="flex items-center gap-2">
            {documents.length > 0 && (
              <Button variant="ghost" size="xs" onClick={toggleAll}>
                {selectedSourceIds.length === documents.length ? "取消全选" : "全选"}
              </Button>
            )}
            <Button
              variant="secondary"
              size="xs"
              icon={<RefreshCw className="h-3 w-3" aria-hidden="true" />}
              onClick={() => void docsQuery.refetch()}
              disabled={!kb}
            >
              刷新列表
            </Button>
            <Button
              variant="danger"
              size="xs"
              disabled={!kb || selectedSourceIds.length === 0}
              loading={loadingPreview}
              icon={<Trash2 className="h-3 w-3" aria-hidden="true" />}
              onClick={() => void runPreview()}
            >
              预览批量移除 ({selectedSourceIds.length})
            </Button>
          </div>
        }
      />

      {documents.length === 0 ? (
        <EmptyState
          compact
          icon={<Files className="h-4 w-4" aria-hidden="true" />}
          title="当前知识库暂无已导入资料"
          description="完成导入后，可在此多选文档并预览批量移除的影响范围。"
        />
      ) : (
        <ul className="max-h-60 space-y-1.5 overflow-y-auto">
          {documents.map((doc) => {
            const id = docIdOf(doc);
            const checked = Boolean(selectedIds[id]);
            return (
              <li
                key={id}
                className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/35 px-3 py-2 text-xs"
              >
                <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-2.5">
                  <input
                    type="checkbox"
                    checked={checked}
                    aria-label={`选择资料 ${doc.name}`}
                    onChange={(e) =>
                      setSelectedIds((prev) => ({ ...prev, [id]: e.target.checked }))
                    }
                    className="h-3.5 w-3.5 shrink-0 cursor-pointer rounded"
                  />
                  <span className="truncate font-medium text-[var(--text-primary)]">{doc.name}</span>
                  <span className="shrink-0 font-mono text-[10px] text-[var(--text-muted)]">
                    {doc.display_type || doc.type}
                  </span>
                </label>
                <div className="flex shrink-0 items-center gap-1.5">
                  {doc.pages != null && (
                    <span className="font-mono text-[10px] text-[var(--text-muted)] tabular-nums">
                      {doc.pages} 页
                    </span>
                  )}
                  <Badge tone="neutral">{doc.status || "indexed"}</Badge>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      <Modal
        open={previewOpen}
        onOpenChange={setPreviewOpen}
        title="批量移除影响范围预览"
        description={`目标知识库：${kb} · 已选择 ${selectedSourceIds.length} 篇资料（仅预览影响范围，不会直接删除）`}
        size="md"
      >
        <div className="space-y-4 text-xs">
          <div className="flex flex-wrap items-center gap-4 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/50 px-3 py-2">
            <label className="inline-flex cursor-pointer items-center gap-1.5">
              <input
                type="checkbox"
                checked={keepRaw}
                onChange={(e) => {
                  const next = e.target.checked;
                  setKeepRaw(next);
                  void runPreview({ keepRaw: next });
                }}
              />
              <span>保留原始文件 (keep_raw)</span>
            </label>
            <label className="inline-flex cursor-pointer items-center gap-1.5">
              <input
                type="checkbox"
                checked={keepEmpty}
                onChange={(e) => {
                  const next = e.target.checked;
                  setKeepEmpty(next);
                  void runPreview({ keepEmpty: next });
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
              className="rounded-lg border border-[var(--status-error-border)] bg-[var(--status-error-soft)] p-3 text-[var(--status-error)]"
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
                <Badge tone={preview.references_complete ? "repaired" : "warning"} dot>
                  {preview.references_complete ? "引用关系完整" : "引用关系不完整"}
                </Badge>
              </div>

              {preview.lose_all_sources.length > 0 && (
                <div className="rounded-lg border border-[var(--status-warning-border)] bg-[var(--status-warning-soft)] p-3">
                  <div className="mb-1.5 flex items-center gap-1.5 font-semibold text-[var(--status-warning)]">
                    <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>将失去全部来源的 Wiki 页面 ({preview.lose_all_sources.length})</span>
                  </div>
                  <ul className="max-h-28 list-disc space-y-0.5 overflow-y-auto pl-4 font-mono text-[11px] text-[var(--text-primary)]">
                    {preview.lose_all_sources.map((p) => (
                      <li key={p}>{p}</li>
                    ))}
                  </ul>
                </div>
              )}

              {preview.affected_pages.length > 0 && (
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/40 p-3">
                  <div className="mb-1.5 font-semibold text-[var(--text-secondary)]">
                    受影响页面 ({preview.affected_pages.length})
                  </div>
                  <ul className="max-h-32 list-disc space-y-0.5 overflow-y-auto pl-4 font-mono text-[11px] text-[var(--text-secondary)]">
                    {preview.affected_pages.map((p) => (
                      <li key={p}>{p}</li>
                    ))}
                  </ul>
                </div>
              )}

              {preview.originals.length > 0 && (
                <div className="text-[11px] text-[var(--text-muted)]">
                  关联原件：{preview.originals.join("、")}
                </div>
              )}
            </div>
          ) : null}

          <div className="flex justify-end gap-2 pt-1">
            <Button variant="ghost" size="sm" onClick={() => setPreviewOpen(false)}>
              关闭
            </Button>
          </div>
        </div>
      </Modal>
    </Card>
  );
};
