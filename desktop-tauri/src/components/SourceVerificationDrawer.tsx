import React, { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  FileSearch,
  FileText,
  RefreshCw,
  Search,
  ShieldCheck,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { apiClient } from "../api/client";
import { buildAssetUrl } from "../api/tauriBridge";
import type {
  CitationExtractTarget,
  CitationVerifyResponse,
  DocumentItem,
} from "../api/types";
import { Badge, Button, EmptyState, Select, SkeletonBlock, type SelectOption } from "./ui";

export function highlightText(content: string, keyword: string): React.ReactNode {
  const q = keyword.trim();
  if (!q) return content;
  const escaped = q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const parts = content.split(new RegExp(`(${escaped})`, "gi"));
  return parts.map((part, idx) =>
    part.toLowerCase() === q.toLowerCase() ? (
      <mark
        key={idx}
        className="rounded bg-[var(--accent-soft)] px-0.5 text-[var(--accent-text-soft)]"
      >
        {part}
      </mark>
    ) : (
      part
    ),
  );
}

export function extractLocalCitationTargets(markdown: string): CitationExtractTarget[] {
  const seen = new Set<string>();
  const results: CitationExtractTarget[] = [];
  const wikiRe = /\[\[([^\]|]+)(?:\|[^\]]+)?\]\]/g;
  let match: RegExpExecArray | null;
  while ((match = wikiRe.exec(markdown)) !== null) {
    const raw = match[1].trim();
    if (!raw || raw.startsWith("original:") || seen.has(raw)) continue;
    seen.add(raw);
    results.push({ target: raw, path: raw.replace(/^\.\//, "") });
  }
  return results;
}

export interface SourceVerificationDrawerProps {
  activeKb: string;
  apiBaseUrl?: string;
  documents: DocumentItem[];
  selectedDoc: DocumentItem | null;
  onSelectDoc: (doc: DocumentItem | null) => void;
  sourcePage: number;
  onSourcePageChange: (page: number) => void;
  anchorMessageId: string | null;
  anchorMessageContent: string;
  selectedCitationIndex: number | null;
  onScrollBackToAnswer: () => void;
  onClose: () => void;
}

export const SourceVerificationDrawer: React.FC<SourceVerificationDrawerProps> = ({
  activeKb,
  apiBaseUrl,
  documents,
  selectedDoc,
  onSelectDoc,
  sourcePage,
  onSourcePageChange,
  anchorMessageId,
  anchorMessageContent,
  selectedCitationIndex,
  onScrollBackToAnswer,
  onClose,
}) => {
  const [zoomScale, setZoomScale] = useState<100 | 125 | 150>(100);
  const [highlightQuery, setHighlightQuery] = useState("");
  const [selectedTargetPath, setSelectedTargetPath] = useState("");
  const [verifying, setVerifying] = useState(false);
  const [verifyResult, setVerifyResult] = useState<CitationVerifyResponse | null>(null);
  const [verifyError, setVerifyError] = useState<string | null>(null);

  const localTargets = useMemo(
    () => extractLocalCitationTargets(anchorMessageContent),
    [anchorMessageContent],
  );

  const extractedTargetsQuery = useQuery({
    queryKey: ["citations-extract", anchorMessageContent],
    queryFn: () => apiClient.extractCitations(anchorMessageContent),
    enabled: Boolean(anchorMessageContent.trim()),
    retry: false,
  });

  const citationTargets = useMemo(() => {
    const remote = extractedTargetsQuery.data?.targets ?? [];
    return remote.length > 0 ? remote : localTargets;
  }, [extractedTargetsQuery.data?.targets, localTargets]);

  const sourcePageQuery = useQuery({
    queryKey: ["doc-source-page", activeKb, selectedDoc?.hash, sourcePage],
    queryFn: () =>
      apiClient.readDocumentSource({
        kb: activeKb,
        hash: selectedDoc!.hash,
        pages: `${sourcePage}-${sourcePage}`,
      }),
    enabled: Boolean(activeKb && selectedDoc),
    retry: false,
  });

  const documentOptions = useMemo<SelectOption[]>(
    () =>
      documents.map((doc) => ({
        value: doc.hash,
        label: doc.name,
        meta: doc.pages ? `${doc.pages}页` : undefined,
        description: doc.display_type || doc.type,
        group: "已入库原文档",
      })),
    [documents],
  );

  const runVerifyCitation = async (targetPath: string, rawTarget?: string) => {
    const cleanPath = targetPath.trim();
    if (!activeKb || !cleanPath) return;
    setVerifying(true);
    setVerifyError(null);
    try {
      const res = await apiClient.verifyCitation({
        kb: activeKb,
        historical_unknown: true,
        reference: {
          target: rawTarget || cleanPath,
          path: cleanPath,
          kind: "reference",
          identity: cleanPath.replace(/\.md$/i, ""),
          name: cleanPath,
          returned: false,
          stored_path: null,
          digest: null,
          view_id: "legacy",
        },
      });
      setVerifyResult(res);
    } catch (err) {
      setVerifyResult(null);
      setVerifyError(err instanceof Error ? err.message : "引文原文核验失败");
    } finally {
      setVerifying(false);
    }
  };

  useEffect(() => {
    if (citationTargets.length === 0) return;
    const idx =
      selectedCitationIndex && selectedCitationIndex >= 1
        ? Math.min(selectedCitationIndex - 1, citationTargets.length - 1)
        : 0;
    const picked = citationTargets[idx];
    if (picked && picked.path !== selectedTargetPath) {
      setSelectedTargetPath(picked.path);
      void runVerifyCitation(picked.path, picked.target);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [citationTargets, selectedCitationIndex, activeKb]);

  const totalPages = sourcePageQuery.data?.pages ?? selectedDoc?.pages ?? 1;
  const renderedSourceText = useMemo(
    () => highlightText(sourcePageQuery.data?.content || "该页无提取文本", highlightQuery),
    [sourcePageQuery.data?.content, highlightQuery],
  );
  const renderedVerifiedExcerpt = useMemo(
    () => (verifyResult ? highlightText(verifyResult.content, highlightQuery) : null),
    [verifyResult, highlightQuery],
  );

  return (
    <aside
      aria-label="原文核对与引文验证抽屉"
      className="ukb-float-island flex h-full w-[420px] shrink-0 flex-col overflow-hidden rounded-[20px]"
    >
      <div className="flex items-center justify-between border-b border-[var(--border-divider)] px-4 py-3.5">
        <div className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent-text-soft)]">
            <FileSearch className="h-4 w-4" aria-hidden="true" />
          </span>
          <span className="text-[0.9375rem] font-semibold tracking-[-0.01em] text-[var(--text-primary)]">
            原文核对与引文验证
          </span>
        </div>
        <div className="flex items-center gap-1">
          {anchorMessageId && (
            <button
              type="button"
              onClick={onScrollBackToAnswer}
              className="inline-flex cursor-pointer items-center gap-1 rounded-full px-2.5 py-1 text-[0.8125rem] font-medium text-[var(--accent-text-soft)] hover:bg-[var(--accent-soft)]"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              返回回答
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭原文核对抽屉"
            className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-xl text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* Controls */}
      <div className="space-y-3 border-b border-[var(--border-divider)] p-4">
        <Select
          ariaLabel="选择已入库原文档"
          data-testid="source-drawer-doc-select"
          value={selectedDoc?.hash ?? ""}
          placeholder="选择已入库文档..."
          emptyText="当前知识库暂无已入库文档"
          leadingIcon={<FileText className="h-4 w-4" />}
          options={documentOptions}
          onValueChange={(nextHash) => {
            const found = documents.find((d) => d.hash === nextHash) ?? null;
            onSelectDoc(found);
            onSourcePageChange(1);
          }}
        />

        <div className="flex items-center gap-2">
          <input
            type="text"
            value={selectedTargetPath}
            onChange={(e) => setSelectedTargetPath(e.target.value)}
            placeholder="引文目标路径，如 summaries/doc"
            aria-label="引文核验目标路径"
            className="ukb-field min-h-8.5 min-w-0 flex-1 rounded-[10px] px-3 py-1.5 font-mono text-[0.8125rem] font-normal text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
          />
          <Button
            variant="subtle"
            size="xs"
            loading={verifying}
            disabled={!activeKb || !selectedTargetPath.trim()}
            icon={<ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />}
            onClick={() => void runVerifyCitation(selectedTargetPath)}
          >
            核验引文
          </Button>
        </div>

        {citationTargets.length > 0 && (
          <div className="flex flex-wrap gap-1.5" aria-label="提取到的引文目标">
            {citationTargets.slice(0, 6).map((item, idx) => {
              const active = selectedTargetPath === item.path;
              return (
                <button
                  key={`${item.path}-${idx}`}
                  type="button"
                  onClick={() => {
                    setSelectedTargetPath(item.path);
                    void runVerifyCitation(item.path, item.target);
                  }}
                  className={`max-w-full cursor-pointer truncate rounded-full border px-2.5 py-0.5 font-mono text-xs font-medium ${
                    active
                      ? "border-transparent bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  [{idx + 1}] {item.path}
                </button>
              );
            })}
          </div>
        )}

        <div className="flex items-center justify-between gap-2 text-sm">
          <div className="flex items-center gap-1">
            <Button
              variant="secondary"
              size="xs"
              disabled={sourcePage <= 1}
              onClick={() => onSourcePageChange(Math.max(1, sourcePage - 1))}
              aria-label="上一页"
            >
              <ChevronLeft className="h-4 w-4" aria-hidden="true" />
            </Button>
            <span className="px-2 font-mono text-[0.8125rem] font-medium text-[var(--text-secondary)] tabular-nums">
              {sourcePage} / {Math.max(1, totalPages)}
            </span>
            <Button
              variant="secondary"
              size="xs"
              disabled={sourcePage >= totalPages}
              onClick={() => onSourcePageChange(Math.min(totalPages, sourcePage + 1))}
              aria-label="下一页"
            >
              <ChevronRight className="h-4 w-4" aria-hidden="true" />
            </Button>
          </div>

          <div className="inline-flex items-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-0.5 text-xs font-medium tabular-nums">
            <button
              type="button"
              onClick={() => setZoomScale((z) => (z === 150 ? 125 : 100))}
              aria-label="缩小原文视图"
              className="inline-flex h-6.5 w-6.5 cursor-pointer items-center justify-center rounded-full hover:bg-[var(--bg-surface)]"
            >
              <ZoomOut className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
            <span className="px-1 font-mono text-[var(--text-secondary)]">{zoomScale}%</span>
            <button
              type="button"
              onClick={() => setZoomScale((z) => (z === 100 ? 125 : 150))}
              aria-label="放大原文视图"
              className="inline-flex h-6.5 w-6.5 cursor-pointer items-center justify-center rounded-full hover:bg-[var(--bg-surface)]"
            >
              <ZoomIn className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        </div>

        <div className="relative">
          <Search
            className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-[var(--text-muted)]"
            aria-hidden="true"
          />
          <input
            type="search"
            value={highlightQuery}
            onChange={(e) => setHighlightQuery(e.target.value)}
            placeholder="高亮核验片段与当前页关键词..."
            aria-label="高亮当前页原文关键词"
            className="ukb-field min-h-9 w-full rounded-[10px] py-1.5 pl-9 pr-3 text-[0.8125rem] font-normal text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
          />
        </div>
      </div>

      {/* Verification Excerpt + Per-Page Source Content */}
      <div className="flex-1 space-y-4 overflow-y-auto p-4 text-sm">
        {(verifying || verifyResult || verifyError) && (
          <section
            aria-label="引文核验结果"
            className={`ukb-semantic-card space-y-2.5 rounded-2xl p-4 ${
              verifyError
                ? "ukb-semantic-error"
                : verifying
                  ? "ukb-semantic-accent"
                  : "ukb-semantic-repaired"
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-sm font-semibold text-[var(--text-primary)]">
                {verifyError ? (
                  <AlertCircle className="h-4 w-4 text-[var(--status-error)]" aria-hidden="true" />
                ) : (
                  <CheckCircle2
                    className="h-4 w-4 text-[var(--status-repaired)]"
                    aria-hidden="true"
                  />
                )}
                <span>引文核验结果</span>
              </div>
              <div className="flex items-center gap-1.5">
                {verifying ? (
                  <Badge tone="accent">核验中</Badge>
                ) : verifyError ? (
                  <Badge tone="error">核验未通过</Badge>
                ) : (
                  <Badge tone="repaired" dot>
                    已核验
                  </Badge>
                )}
                {selectedTargetPath && !verifying && (
                  <button
                    type="button"
                    onClick={() => void runVerifyCitation(selectedTargetPath)}
                    aria-label="重新核验引文"
                    className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-full text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                  >
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                )}
              </div>
            </div>

            {verifying ? (
              <SkeletonBlock lines={3} />
            ) : verifyError ? (
              <p className="text-[0.8125rem] leading-normal text-[var(--status-error)]">
                {verifyError}
              </p>
            ) : verifyResult ? (
              <>
                <p className="rounded-xl bg-[var(--bg-elevated)] px-3 py-2 text-[0.8125rem] leading-normal text-[var(--text-secondary)]">
                  {verifyResult.note}
                </p>
                <div className="max-h-48 overflow-y-auto rounded-xl bg-[var(--bg-canvas)]/70 p-3">
                  <pre className="whitespace-pre-wrap font-sans text-[0.8125rem] leading-relaxed text-[var(--text-primary)]">
                    {renderedVerifiedExcerpt}
                  </pre>
                </div>
              </>
            ) : null}
          </section>
        )}

        {sourcePageQuery.isLoading ? (
          <SkeletonBlock lines={7} />
        ) : sourcePageQuery.data ? (
          <div className="space-y-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4">
            {(sourcePageQuery.data.images ?? []).map((img, idx) =>
              img.path &&
              sourcePageQuery.data?.source_id &&
              sourcePageQuery.data?.unit_revision_id ? (
                <div
                  key={idx}
                  className="overflow-auto rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)]"
                >
                  <img
                    src={buildAssetUrl(
                      "/api/v1/document/source-image",
                      {
                        kb: activeKb,
                        source_id: sourcePageQuery.data.source_id,
                        unit_revision_id: sourcePageQuery.data.unit_revision_id,
                        path: img.path,
                      },
                      apiBaseUrl,
                    )}
                    alt={img.caption || `第 ${sourcePage} 页原件预览`}
                    style={{ width: `${zoomScale}%`, maxWidth: "none" }}
                    className="block rounded-xl"
                  />
                </div>
              ) : null,
            )}
            <pre
              style={{ fontSize: `${Math.round((14 * zoomScale) / 100)}px` }}
              className="whitespace-pre-wrap font-sans leading-relaxed text-[var(--text-secondary)]"
            >
              {renderedSourceText}
            </pre>
          </div>
        ) : (
          <EmptyState
            compact
            icon={<FileSearch className="h-5 w-5" aria-hidden="true" />}
            title="选择文档按页核对"
            description="支持引文核验比对原文依据，并按需翻阅单页文本与提取图像。"
          />
        )}
      </div>
    </aside>
  );
};
