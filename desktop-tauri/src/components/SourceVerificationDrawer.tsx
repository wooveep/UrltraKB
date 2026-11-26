import React, { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  FileSearch,
  FileText,
  Info,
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
  CitationReference,
  CitationVerifyResponse,
  DocumentItem,
} from "../api/types";
import {
  Badge,
  Button,
  EmptyState,
  Select,
  SkeletonBlock,
  type BadgeTone,
  type SelectOption,
} from "./ui";

export type CitationVerificationTier = "verified_read" | "mentioned_only" | "historical_live";

export interface CitationStatusMeta {
  tier: CitationVerificationTier;
  label: string;
  tone: BadgeTone;
  semanticClass: string;
  description: string;
}

const READABLE_DOC_STATUSES = new Set([
  "completed",
  "succeeded",
  "indexed",
  "published",
  "ok",
  "ready",
]);

export function isDocumentPublished(doc: DocumentItem | null | undefined): boolean {
  if (!doc || !doc.status) return true;
  return READABLE_DOC_STATUSES.has(doc.status.trim().toLowerCase());
}

/**
 * Honest 3-state citation verification badge resolver (eliminates false green badges):
 * 1. `returned && !historical_unknown` -> 已回读核验 (repaired / teal-green)
 * 2. `!returned && !historical_unknown` -> 仅提及未回读 (accent / mist-blue)
 * 3. `historical_unknown` -> 实时快照（未绑定生成时版本） (warning / amber)
 */
export function resolveCitationStatus(ref: {
  returned?: boolean;
  historical_unknown?: boolean;
}): CitationStatusMeta {
  if (ref.historical_unknown) {
    return {
      tier: "historical_live",
      label: "实时快照（未绑定生成时版本）",
      tone: "warning",
      semanticClass: "ukb-semantic-warning",
      description: "历史老会话缺少生成时快照，当前展示的是知识库实时内容。",
    };
  }
  if (ref.returned) {
    return {
      tier: "verified_read",
      label: "已回读核验",
      tone: "repaired",
      semanticClass: "ukb-semantic-repaired",
      description: "回答生成时已实际回读该原文版本，并已锁定摘要与发布快照。",
    };
  }
  return {
    tier: "mentioned_only",
    label: "仅提及未回读",
    tone: "accent",
    semanticClass: "ukb-semantic-accent",
    description: "回答文本引用了该目标，但生成过程未直接回读对应原文片段，请人工核对。",
  };
}

/**
 * Clean machine-generated structural artifacts (`[Physical page N]`, raw CAS image path lines)
 * from PDF/document source text before displaying in the verification drawer.
 */
export function formatSourcePageText(raw: string): string {
  if (!raw) return "";
  const cleanedLines = raw
    .replace(/\r\n/g, "\n")
    .split("\n")
    .filter((line) => {
      const trimmed = line.trim();
      if (/^\[Physical\s+page\s+\d+(?:\s*[^\]]*)?\]$/i.test(trimmed)) return false;
      if (/^(?:!\[[^\]]*\]\()?images\/[^\s)]+\.(?:png|jpe?g|webp|gif|svg|bmp)\)?$/i.test(trimmed)) {
        return false;
      }
      return true;
    });
  return cleanedLines
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

/**
 * Extract inline page hints like `（P13）`, `(p. 20)`, `P20-22`, `第 39 页` from an answer
 * so users can jump directly to cited pages even when natural-language prose omits `[[wikilink]]`.
 */
export function extractPageHints(markdown: string): number[] {
  if (!markdown) return [];
  const pages = new Set<number>();
  const addNum = (raw: string) => {
    const n = Number.parseInt(raw, 10);
    if (Number.isFinite(n) && n >= 1 && n <= 9999) {
      pages.add(n);
    }
  };

  // Match Chinese "第 20 页" / "第13-15页" / "第 13、14 页"
  const zhRe = /第\s*(\d{1,4})(?:\s*[-–—~、,，]\s*(\d{1,4}))*\s*页/g;
  let m: RegExpExecArray | null;
  while ((m = zhRe.exec(markdown)) !== null) {
    const nums = m[0].match(/\d{1,4}/g) ?? [];
    for (const token of nums) addNum(token);
  }

  // Match parenthetical or standalone page markers: (P13), （P20-21）, (p. 20), P13
  const pRe = /(?:^|[\s(（【\[,;，；、])(?:[Pp]\.?\s*)(\d{1,4})(?:\s*[-–—~]\s*(\d{1,4}))?(?=$|[\s)）】\],;，；。、])/g;
  while ((m = pRe.exec(markdown)) !== null) {
    addNum(m[1]);
    if (m[2]) addNum(m[2]);
  }

  return Array.from(pages)
    .sort((a, b) => a - b)
    .slice(0, 12);
}

export function extractFirstLocationPage(
  locations?: Array<Record<string, unknown>>,
): number | null {
  if (!locations || locations.length === 0) return null;
  for (const loc of locations) {
    if (typeof loc.page === "number" && loc.page >= 1) return Math.trunc(loc.page);
    if (typeof loc.page === "string") {
      const m = loc.page.match(/\d+/);
      if (m) return Number.parseInt(m[0], 10);
    }
    if (Array.isArray(loc.pages) && loc.pages.length > 0) {
      for (const item of loc.pages) {
        if (typeof item === "number" && item >= 1) return Math.trunc(item);
        if (typeof item === "string") {
          const m = item.match(/\d+/);
          if (m) return Number.parseInt(m[0], 10);
        }
      }
    }
    if (typeof loc.pages === "string" && loc.pages.trim()) {
      const m = loc.pages.match(/\d+/);
      if (m) return Number.parseInt(m[0], 10);
    }
  }
  return null;
}

function findMatchingDocument(
  documents: DocumentItem[],
  ref: CitationReference,
): DocumentItem | null {
  if (documents.length === 0) return null;
  const identity = (ref.identity || "").trim();
  const name = (ref.name || "").trim().toLowerCase();
  const pathLower = (ref.path || "").trim().toLowerCase();

  if (identity) {
    const byId = documents.find((d) => d.source_id === identity || d.hash === identity);
    if (byId) return byId;
  }
  if (name) {
    const byName = documents.find((d) => d.name.toLowerCase() === name);
    if (byName) return byName;
  }
  if (pathLower) {
    const byPath = documents.find(
      (d) => pathLower.includes(d.name.toLowerCase()) || (d.hash && pathLower.includes(d.hash)),
    );
    if (byPath) return byPath;
  }
  return null;
}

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

function buildFallbackCitationReference(target: string, path: string): CitationReference {
  const cleanPath = path.trim();
  return {
    target: target || cleanPath,
    path: cleanPath,
    kind: "reference",
    identity: cleanPath.replace(/\.md$/i, ""),
    name: cleanPath,
    returned: false,
    stored_path: null,
    digest: null,
    view_id: "legacy",
    historical_unknown: true,
  };
}

function buildVerifyReferencePayload(ref: CitationReference): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    target: ref.target || ref.path,
    path: ref.path,
    kind: ref.kind || "reference",
    identity: ref.identity || ref.path.replace(/\.md$/i, ""),
    name: ref.name || ref.path,
    returned: Boolean(ref.returned),
    view_id: ref.view_id || "legacy",
    stored_path: ref.stored_path ?? null,
    digest: ref.digest ?? null,
  };
  if (ref.stored_root !== undefined) payload.stored_root = ref.stored_root;
  if (ref.publication_id !== undefined && ref.publication_id !== null) {
    payload.publication_id = ref.publication_id;
  }
  if (ref.storage_identity !== undefined && ref.storage_identity !== null) {
    payload.storage_identity = ref.storage_identity;
  }
  if (
    ref.provenance_storage_identity !== undefined &&
    ref.provenance_storage_identity !== null
  ) {
    payload.provenance_storage_identity = ref.provenance_storage_identity;
  }
  if (ref.locations !== undefined) payload.locations = ref.locations;
  if (ref.source_revision_id !== undefined) payload.source_revision_id = ref.source_revision_id;
  if (ref.unit_id !== undefined) payload.unit_id = ref.unit_id;
  if (ref.unit_revision_id !== undefined) payload.unit_revision_id = ref.unit_revision_id;
  if (ref.knowledge_revision_id !== undefined) {
    payload.knowledge_revision_id = ref.knowledge_revision_id;
  }
  return payload;
}

function formatLocations(locations?: Array<Record<string, unknown>>): string | null {
  if (!locations || locations.length === 0) return null;
  const labels = locations
    .map((loc) => {
      if (typeof loc.pages === "string" && loc.pages) return `p.${loc.pages}`;
      if (Array.isArray(loc.pages) && loc.pages.length > 0) {
        const nums = loc.pages.filter((v) => typeof v === "number" || typeof v === "string");
        if (nums.length === 1) return `p.${nums[0]}`;
        if (nums.length > 1) return `p.${nums[0]}-${nums[nums.length - 1]}`;
      }
      if (typeof loc.page === "number" || typeof loc.page === "string") return `p.${loc.page}`;
      if (typeof loc.section === "string" && loc.section) return loc.section;
      return null;
    })
    .filter((v): v is string => Boolean(v));
  return labels.length > 0 ? Array.from(new Set(labels)).join(", ") : null;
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
  anchorCitations?: CitationReference[];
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
  anchorCitations,
  selectedCitationIndex,
  onScrollBackToAnswer,
  onClose,
}) => {
  const [zoomScale, setZoomScale] = useState<100 | 125 | 150>(100);
  const [highlightQuery, setHighlightQuery] = useState("");
  const [selectedTargetPath, setSelectedTargetPath] = useState("");
  const [activeRef, setActiveRef] = useState<CitationReference | null>(null);
  const [browseCurrentDocument, setBrowseCurrentDocument] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [verifyResult, setVerifyResult] = useState<CitationVerifyResponse | null>(null);
  const [verifyError, setVerifyError] = useState<string | null>(null);
  const verifySequence = useRef(0);

  const hasRealSnapshot = Boolean(anchorCitations && anchorCitations.length > 0);

  const localTargets = useMemo(
    () => (hasRealSnapshot ? [] : extractLocalCitationTargets(anchorMessageContent)),
    [hasRealSnapshot, anchorMessageContent],
  );

  // Only call legacy markdown extraction when real backend citation snapshots are absent
  const extractedTargetsQuery = useQuery({
    queryKey: ["citations-extract", anchorMessageContent],
    queryFn: () => apiClient.extractCitations(anchorMessageContent),
    enabled: !hasRealSnapshot && Boolean(anchorMessageContent.trim()),
    retry: false,
  });

  const citationItems = useMemo<CitationReference[]>(() => {
    if (hasRealSnapshot && anchorCitations) {
      return anchorCitations.map((ref) => ({
        ...ref,
        returned: Boolean(ref.returned),
        historical_unknown: Boolean(ref.historical_unknown),
      }));
    }
    const remote = extractedTargetsQuery.data?.targets ?? [];
    const fallbackTargets = remote.length > 0 ? remote : localTargets;
    return fallbackTargets.map((item) => buildFallbackCitationReference(item.target, item.path));
  }, [hasRealSnapshot, anchorCitations, extractedTargetsQuery.data?.targets, localTargets]);

  const pageHints = useMemo(() => extractPageHints(anchorMessageContent), [anchorMessageContent]);
  const snapshotRef = !browseCurrentDocument && activeRef && !activeRef.historical_unknown
    ? activeRef
    : null;
  const pagedSnapshot = snapshotRef?.kind === "source" && snapshotRef.publication_id &&
    snapshotRef.storage_identity && (
      extractFirstLocationPage(snapshotRef.locations) !== null ||
      (snapshotRef.path.endsWith(".json") && !snapshotRef.path.endsWith(".content.json"))
    ) ? snapshotRef : null;
  const browseLive = browseCurrentDocument || (
    !snapshotRef && (citationItems.length === 0 || Boolean(activeRef?.historical_unknown))
  );

  const sourcePageQuery = useQuery({
    queryKey: ["doc-source-page", activeKb, pagedSnapshot
      ? buildVerifyReferencePayload(pagedSnapshot)
      : selectedDoc?.hash, sourcePage],
    queryFn: () =>
      pagedSnapshot
        ? apiClient.readCitationPage({
          kb: activeKb, reference: buildVerifyReferencePayload(pagedSnapshot), page: sourcePage,
        })
        : apiClient.readDocumentSource({
          kb: activeKb,
          hash: selectedDoc!.hash,
          pages: `${sourcePage}-${sourcePage}`,
        }),
    enabled: Boolean(activeKb && (pagedSnapshot || (browseLive && selectedDoc))),
    retry: false,
  });

  const documentOptions = useMemo<SelectOption[]>(
    () =>
      documents.map((doc) => {
        const published = isDocumentPublished(doc);
        const pageLabel = doc.pages ? `${doc.pages}页` : undefined;
        return {
          value: doc.hash,
          label: doc.name,
          meta: published ? pageLabel : pageLabel ? `未发布 · ${pageLabel}` : "未发布",
          description: published
            ? doc.display_type || doc.type
            : `${doc.display_type || doc.type} · ${doc.status || "暂停"}`,
          group: published ? "已发布原文档" : "暂停 / 未发布文档",
        };
      }),
    [documents],
  );

  const runVerifyReference = async (ref: CitationReference) => {
    const cleanPath = ref.path.trim();
    if (!activeKb || !cleanPath) return;
    const sequence = ++verifySequence.current;
    setActiveRef(ref);
    setBrowseCurrentDocument(false);
    setSelectedTargetPath(cleanPath);

    if (ref.historical_unknown) {
      const matchedDoc = findMatchingDocument(documents, ref);
      if (matchedDoc && matchedDoc.hash !== selectedDoc?.hash) onSelectDoc(matchedDoc);
    }
    onSourcePageChange(extractFirstLocationPage(ref.locations) ?? 1);

    setVerifying(true);
    setVerifyResult(null);
    setVerifyError(null);
    const isHistoricalUnknown = Boolean(ref.historical_unknown);
    try {
      const res = await apiClient.verifyCitation({
        kb: activeKb,
        historical_unknown: isHistoricalUnknown,
        reference: buildVerifyReferencePayload(ref),
      });
      if (sequence === verifySequence.current) setVerifyResult(res);
    } catch (err) {
      if (sequence === verifySequence.current) {
        setVerifyError(err instanceof Error ? err.message : "引文原文核验失败");
      }
    } finally {
      if (sequence === verifySequence.current) setVerifying(false);
    }
  };

  const runVerifyManualPath = async (rawPath: string) => {
    const cleanPath = rawPath.trim();
    if (!cleanPath) return;
    const matched = citationItems.find(
      (item) => item.path === cleanPath || item.target === cleanPath,
    );
    await runVerifyReference(matched ?? buildFallbackCitationReference(cleanPath, cleanPath));
  };

  useEffect(() => {
    if (citationItems.length === 0) {
      setActiveRef(null);
      setVerifyResult(null);
      setVerifying(false);
      setVerifyError(null);
      return;
    }
    const idx =
      selectedCitationIndex && selectedCitationIndex >= 1
        ? Math.min(selectedCitationIndex - 1, citationItems.length - 1)
        : 0;
    const picked = citationItems[idx];
    if (picked) {
      void runVerifyReference(picked);
    }
    return () => { verifySequence.current += 1; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [citationItems, selectedCitationIndex, activeKb, anchorMessageId]);

  const activeStatus = useMemo(
    () =>
      activeRef
        ? resolveCitationStatus(activeRef)
        : resolveCitationStatus({ historical_unknown: true }),
    [activeRef],
  );

  const activeLocationsLabel = useMemo(() => formatLocations(activeRef?.locations), [activeRef]);

  const totalPages = sourcePageQuery.data?.pages ?? (pagedSnapshot ? sourcePage : selectedDoc?.pages) ?? 1;

  const pageImages = useMemo(() => {
    const raw = sourcePageQuery.data?.images ?? [];
    const seen = new Set<string>();
    return raw.filter((img) => {
      if (!img.path || seen.has(img.path)) return false;
      seen.add(img.path);
      return true;
    });
  }, [sourcePageQuery.data?.images]);

  const renderedSourceText = useMemo(() => {
    const cleaned = formatSourcePageText(sourcePageQuery.data?.content || "");
    return highlightText(cleaned || "该页无提取文本", highlightQuery);
  }, [sourcePageQuery.data?.content, highlightQuery]);

  const renderedVerifiedExcerpt = useMemo(() => {
    if (!verifyResult) return null;
    const cleaned = formatSourcePageText(verifyResult.content);
    return highlightText(cleaned || verifyResult.content, highlightQuery);
  }, [verifyResult, highlightQuery]);

  const handleJumpToPageHint = (page: number) => {
    if (snapshotRef) {
      if (pagedSnapshot) onSourcePageChange(page);
      return;
    }
    if (!selectedDoc && documents.length > 0) {
      const preferred = documents.find((d) => isDocumentPublished(d)) ?? documents[0];
      onSelectDoc(preferred);
    }
    const maxPages = selectedDoc?.pages && selectedDoc.pages > 0 ? selectedDoc.pages : page;
    onSourcePageChange(Math.max(1, Math.min(page, maxPages)));
  };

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
            setBrowseCurrentDocument(true);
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
            onClick={() => void runVerifyManualPath(selectedTargetPath)}
          >
            核验引文
          </Button>
        </div>

        {citationItems.length > 0 && (
          <div className="flex flex-wrap gap-1.5" aria-label="提取到的引文目标">
            {citationItems.slice(0, 8).map((item, idx) => {
              const active = selectedTargetPath === item.path;
              const statusMeta = resolveCitationStatus(item);
              const locLabel = formatLocations(item.locations);
              const dotColor =
                statusMeta.tone === "repaired"
                  ? "bg-[var(--status-repaired)]"
                  : statusMeta.tone === "warning"
                    ? "bg-[var(--status-warning)]"
                    : "bg-[var(--accent)]";
              return (
                <button
                  key={`${item.path}-${idx}`}
                  type="button"
                  title={`${item.name || item.path}${locLabel ? ` (${locLabel})` : ""} · ${statusMeta.label}`}
                  onClick={() => void runVerifyReference(item)}
                  className={`inline-flex max-w-full cursor-pointer items-center gap-1.5 truncate rounded-full border px-2.5 py-0.5 font-mono text-xs font-medium ${
                    active
                      ? "border-transparent bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <span
                    className={`h-1.5 w-1.5 shrink-0 rounded-full ${dotColor}`}
                    aria-hidden="true"
                  />
                  <span className="truncate">
                    [{idx + 1}] {item.name || item.path}
                    {locLabel ? ` · ${locLabel}` : ""}
                  </span>
                </button>
              );
            })}
          </div>
        )}

        {pageHints.length > 0 && (!snapshotRef || pagedSnapshot) && (
          <div
            className="flex flex-wrap items-center gap-1.5"
            aria-label="回答提及页码快速跳转"
            data-testid="source-page-hints"
          >
            <span className="text-xs font-medium text-[var(--text-muted)]">快速跳页：</span>
            {pageHints.map((p) => {
              const isCurrent = sourcePage === p;
              return (
                <button
                  key={p}
                  type="button"
                  onClick={() => handleJumpToPageHint(p)}
                  className={`inline-flex cursor-pointer items-center rounded-full border px-2 py-0.5 font-mono text-xs font-medium transition-colors ${
                    isCurrent
                      ? "border-transparent bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  P{p}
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
            data-testid="citation-verify-panel"
            className={`ukb-semantic-card space-y-2.5 rounded-2xl p-4 ${
              verifyError
                ? "ukb-semantic-error"
                : verifying
                  ? "ukb-semantic-accent"
                  : activeStatus.semanticClass
            }`}
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-sm font-semibold text-[var(--text-primary)]">
                {verifyError ? (
                  <AlertCircle className="h-4 w-4 text-[var(--status-error)]" aria-hidden="true" />
                ) : activeStatus.tier === "verified_read" ? (
                  <CheckCircle2
                    className="h-4 w-4 text-[var(--status-repaired)]"
                    aria-hidden="true"
                  />
                ) : activeStatus.tier === "historical_live" ? (
                  <AlertTriangle
                    className="h-4 w-4 text-[var(--status-warning)]"
                    aria-hidden="true"
                  />
                ) : (
                  <Info className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
                )}
                <span>引文核验结果</span>
              </div>
              <div className="flex items-center gap-1.5">
                {verifying ? (
                  <Badge tone="accent">核验中</Badge>
                ) : verifyError ? (
                  <Badge tone="error">核验未通过</Badge>
                ) : (
                  <Badge
                    tone={activeStatus.tone}
                    dot
                    data-testid="citation-status-badge"
                    data-citation-tier={activeStatus.tier}
                  >
                    {activeStatus.label}
                  </Badge>
                )}
                {selectedTargetPath && !verifying && (
                  <button
                    type="button"
                    onClick={() =>
                      void (activeRef
                        ? runVerifyReference(activeRef)
                        : runVerifyManualPath(selectedTargetPath))
                    }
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
                  {verifyResult.note || activeStatus.description}
                </p>
                {(activeLocationsLabel || activeRef?.publication_id) && (
                  <div className="flex flex-wrap items-center gap-1.5 text-xs text-[var(--text-muted)]">
                    {activeLocationsLabel && (
                      <Badge tone="neutral">定位：{activeLocationsLabel}</Badge>
                    )}
                    {activeRef?.publication_id && (
                      <Badge tone="neutral" className="font-mono">
                        快照 {activeRef.publication_id.slice(0, 8)}
                      </Badge>
                    )}
                  </div>
                )}
                <div className="max-h-48 overflow-y-auto rounded-xl bg-[var(--bg-canvas)]/70 p-3">
                  <pre className="whitespace-pre-wrap font-sans text-[0.8125rem] leading-relaxed text-[var(--text-primary)]">
                    {renderedVerifiedExcerpt}
                  </pre>
                </div>
              </>
            ) : null}
          </section>
        )}

        {!pagedSnapshot && !browseLive ? null : sourcePageQuery.isLoading ? (
          <SkeletonBlock lines={7} />
        ) : sourcePageQuery.isError ? (
          <section
            aria-label="文档原文暂不可用"
            data-testid="source-doc-unavailable"
            className="ukb-semantic-card ukb-semantic-warning space-y-2 rounded-2xl p-4"
          >
            <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
              <AlertTriangle className="h-4 w-4 text-[var(--status-warning)]" aria-hidden="true" />
              <span>当前文档暂无可预览原文</span>
            </div>
            <p className="text-[0.8125rem] leading-relaxed text-[var(--text-secondary)]">
              {!pagedSnapshot && selectedDoc && !isDocumentPublished(selectedDoc)
                ? `文档「${selectedDoc.name}」当前处于未发布/暂停状态（${selectedDoc.status}），尚未生成可核对的正文快照。请前往「知识库 → 资料」查看诊断并修复重试。`
                : sourcePageQuery.error instanceof Error
                  ? sourcePageQuery.error.message
                  : "读取该页原文失败，请切换其他已发布文档或稍后重试。"}
            </p>
            {selectedDoc?.message && (
              <p className="rounded-xl bg-[var(--bg-elevated)] px-3 py-2 font-mono text-xs text-[var(--text-muted)]">
                {selectedDoc.message}
              </p>
            )}
          </section>
        ) : sourcePageQuery.data ? (
          <div className="space-y-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4">
            <div className="flex items-center justify-between gap-2 border-b border-[var(--border-divider)] pb-2 text-xs text-[var(--text-muted)]">
              <span className="truncate font-medium text-[var(--text-secondary)]">
                {pagedSnapshot ? "生成时快照" : "当前版本"} · {sourcePageQuery.data.doc_name || selectedDoc?.name} · 第 {sourcePage} 页
              </span>
              {pageImages.length > 0 && <Badge tone="neutral">{pageImages.length} 张插图</Badge>}
            </div>
            {pageImages.map((img, idx) =>
              img.path &&
              sourcePageQuery.data?.source_id &&
              sourcePageQuery.data?.unit_revision_id ? (
                <div
                  key={img.path || idx}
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
