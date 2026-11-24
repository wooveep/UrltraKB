import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeftRight,
  BookOpen,
  ChevronDown,
  Edit3,
  Eye,
  FileText,
  Link2,
  MessageSquare,
  PanelLeft,
  PanelRight,
  RefreshCw,
  Save,
  Search,
} from "lucide-react";
import { ApiError, apiClient } from "../api/client";
import { MarkdownRenderer, stripFrontmatter } from "../components/MarkdownRenderer";
import { Badge, Button, EmptyState, Kbd, SkeletonBlock } from "../components/ui";
import { useAppStore } from "../store/useAppStore";

export const WikiPage: React.FC = () => {
  const {
    activeKb,
    selectedWikiPath,
    navigateToWikiPage,
    focusContextInChat,
    connection,
    pushToast,
  } = useAppStore();

  const [search, setSearch] = useState("");
  const [activePath, setActivePath] = useState<string | null>(selectedWikiPath);
  const [viewMode, setViewMode] = useState<"preview" | "split" | "edit">("preview");
  const [leftOpen, setLeftOpen] = useState(true);
  const [rightOpen, setRightOpen] = useState(true);
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, boolean>>({});
  const [draft, setDraft] = useState("");
  const [baselineContent, setBaselineContent] = useState("");
  const [saving, setSaving] = useState(false);
  const [conflictError, setConflictError] = useState<string | null>(null);

  useEffect(() => {
    if (selectedWikiPath) setActivePath(selectedWikiPath);
  }, [selectedWikiPath]);

  const listQuery = useQuery({
    queryKey: ["kb-list", activeKb],
    queryFn: () => apiClient.listDocuments(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const sections = useMemo(() => {
    const data = listQuery.data;
    if (!data) return [];
    const q = search.trim().toLowerCase();
    const groups = [
      { key: "summaries", label: "文档摘要", items: data.summaries },
      { key: "concepts", label: "核心概念", items: data.concepts },
      { key: "entities", label: "实体词条", items: data.entities },
      { key: "reports", label: "专题报告", items: data.reports },
    ];
    return groups.map((g) => ({
      ...g,
      items: g.items
        .map((name) =>
          name.includes("/") ? name.replace(/\.md$/i, "") : `${g.key}/${name.replace(/\.md$/i, "")}`,
        )
        .filter((full) => !q || full.toLowerCase().includes(q)),
    }));
  }, [listQuery.data, search]);

  useEffect(() => {
    if (!activePath && sections.length > 0) {
      const first = sections.flatMap((s) => s.items)[0];
      if (first) setActivePath(first);
    }
  }, [sections, activePath]);

  const pageQuery = useQuery({
    queryKey: ["wiki-page", activeKb, activePath],
    queryFn: () => apiClient.readPage(activeKb, activePath!),
    enabled: Boolean(activeKb && activePath),
    retry: false,
  });

  const linksQuery = useQuery({
    queryKey: ["wiki-links", activeKb, activePath],
    queryFn: () => apiClient.getPageLinks(activeKb, activePath!),
    enabled: Boolean(activeKb && activePath),
    retry: false,
  });

  useEffect(() => {
    if (pageQuery.data) {
      const stripped = stripFrontmatter(pageQuery.data.content);
      setDraft(stripped);
      setBaselineContent(stripped);
      setConflictError(null);
    }
  }, [pageQuery.data]);

  const isDirty = draft !== baselineContent;

  const handleSave = useCallback(async () => {
    if (!activeKb || !activePath || !pageQuery.data) return;
    if (!pageQuery.data.publication_id || !pageQuery.data.version) {
      pushToast({
        title: "无法执行乐观锁保存",
        description: "当前页面缺少 publication_id 或 version 元数据。",
        tone: "warning",
      });
      return;
    }
    setSaving(true);
    setConflictError(null);
    try {
      const res = await apiClient.savePage({
        kb: activeKb,
        path: activePath,
        content: draft,
        publication_id: pageQuery.data.publication_id,
        version: pageQuery.data.version,
      });
      setBaselineContent(draft);
      pushToast({
        title: `已保存 ${res.target}`,
        description:
          res.ghosts_stripped.length > 0
            ? `已自动降级 ${res.ghosts_stripped.length} 个未定义双链`
            : undefined,
        tone: "success",
      });
      void pageQuery.refetch();
      void linksQuery.refetch();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setConflictError(
          "检测到页面版本冲突（后台编译或并发编辑已更新此页）。本地草稿仍受保护，可备份草稿或重新加载最新版。",
        );
      } else {
        pushToast({
          title: "保存失败",
          description: err instanceof Error ? err.message : String(err),
          tone: "error",
        });
      }
    } finally {
      setSaving(false);
    }
  }, [activeKb, activePath, draft, linksQuery, pageQuery, pushToast]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        if (isDirty && !saving) {
          e.preventDefault();
          void handleSave();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [handleSave, isDirty, saving]);

  return (
    <div className="flex h-full min-h-0 gap-3.5">
      {/* Left Minimal Wiki Directory Tree */}
      {leftOpen && (
        <aside
          aria-label="Wiki 页面目录"
          className="ukb-card flex w-60 shrink-0 flex-col overflow-hidden rounded-[20px]"
        >
          <div className="border-b border-[var(--border-subtle)] p-3">
            <div className="relative">
              <Search
                className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-[var(--text-muted)]"
                aria-hidden="true"
              />
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="过滤 Wiki 笔记..."
                aria-label="过滤 Wiki 页面"
                className="w-full rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/70 py-1.5 pl-8.5 pr-3 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
              />
            </div>
          </div>

          <div className="flex-1 space-y-3 overflow-y-auto p-2.5">
            {!activeKb ? (
              <p className="p-3 text-xs text-[var(--text-muted)]">请先选择一个知识库。</p>
            ) : listQuery.isLoading ? (
              <SkeletonBlock lines={6} className="p-2" />
            ) : sections.every((s) => s.items.length === 0) ? (
              <p className="p-3 text-xs text-[var(--text-muted)]">
                暂无匹配的 Wiki 页面，请先导入资料或清空筛选词。
              </p>
            ) : (
              sections.map(
                (group) =>
                  group.items.length > 0 && (
                    <div key={group.key}>
                      <button
                        type="button"
                        onClick={() =>
                          setCollapsedGroups((prev) => ({
                            ...prev,
                            [group.key]: !prev[group.key],
                          }))
                        }
                        aria-expanded={!collapsedGroups[group.key]}
                        className="mb-1 flex w-full cursor-pointer items-center justify-between rounded-lg px-2 py-1 text-[11px] font-semibold text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                      >
                        <span className="inline-flex items-center gap-1">
                          <ChevronDown
                            className={`h-3 w-3 transition-transform ${
                              collapsedGroups[group.key] ? "-rotate-90" : ""
                            }`}
                            aria-hidden="true"
                          />
                          {group.label}
                        </span>
                        <span className="font-mono text-[10px] tabular-nums">
                          {group.items.length}
                        </span>
                      </button>

                      {!collapsedGroups[group.key] && (
                        <ul className="space-y-0.5">
                          {group.items.map((itemPath) => {
                            const label = itemPath.split("/").pop() ?? itemPath;
                            const selected = activePath === itemPath;
                            return (
                              <li key={itemPath}>
                                <button
                                  type="button"
                                  onClick={() => setActivePath(itemPath)}
                                  className={`flex w-full cursor-pointer items-center gap-2 rounded-xl px-2.5 py-1.5 text-left text-xs transition-colors ${
                                    selected
                                      ? "bg-[var(--accent-soft)] font-semibold text-[var(--accent-text-soft)]"
                                      : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                                  }`}
                                >
                                  <FileText
                                    className="h-3.5 w-3.5 shrink-0 opacity-70"
                                    aria-hidden="true"
                                  />
                                  <span className="truncate">{label}</span>
                                </button>
                              </li>
                            );
                          })}
                        </ul>
                      )}
                    </div>
                  ),
              )
            )}
          </div>
        </aside>
      )}

      {/* Center Pure-White Editorial Reading Sheet */}
      <div className="ukb-card flex min-w-0 flex-1 flex-col overflow-hidden rounded-[20px]">
        <div className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-elevated)]/45 px-3.5 py-2">
          <div className="flex min-w-0 items-center gap-2">
            <button
              type="button"
              onClick={() => setLeftOpen((o) => !o)}
              aria-label={leftOpen ? "收起页面目录" : "展开页面目录"}
              aria-pressed={leftOpen}
              className="inline-flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-xl text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            >
              <PanelLeft className="h-3.5 w-3.5" aria-hidden="true" />
            </button>

            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <h1 className="truncate font-mono text-xs font-semibold text-[var(--text-primary)]">
                  {activePath || "未选择页面"}
                </h1>
                {isDirty && (
                  <Badge tone="warning" dot>
                    未保存
                  </Badge>
                )}
              </div>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            {/* Floating Segmented Read / Split / Edit Switch */}
            <div
              role="group"
              aria-label="视图模式"
              className="inline-flex rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-0.5 text-xs"
            >
              {(
                [
                  { id: "preview", label: "阅读", icon: Eye },
                  { id: "split", label: "分屏", icon: ArrowLeftRight },
                  { id: "edit", label: "编辑", icon: Edit3 },
                ] as const
              ).map(({ id, label, icon: Icon }) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => setViewMode(id)}
                  aria-pressed={viewMode === id}
                  className={`inline-flex cursor-pointer items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-medium transition-colors ${
                    viewMode === id
                      ? "bg-[var(--accent-soft)] font-semibold text-[var(--accent-text-soft)]"
                      : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <Icon className="h-3 w-3" aria-hidden="true" />
                  {label}
                </button>
              ))}
            </div>

            {activePath && (
              <Button
                variant="subtle"
                size="xs"
                icon={<MessageSquare className="h-3 w-3" aria-hidden="true" />}
                onClick={() =>
                  focusContextInChat(
                    { id: activePath, label: activePath, kind: "wiki" },
                    `请基于 Wiki 页面「${activePath}」做深度延伸解读，并关联其他相关概念。`,
                  )
                }
              >
                提问
              </Button>
            )}

            <Button
              variant={isDirty ? "primary" : "secondary"}
              size="xs"
              loading={saving}
              disabled={!pageQuery.data || !isDirty}
              icon={<Save className="h-3.5 w-3.5" aria-hidden="true" />}
              onClick={() => void handleSave()}
            >
              <span>保存</span>
              <Kbd className="hidden 2xl:inline-flex">⌘S</Kbd>
            </Button>

            <button
              type="button"
              onClick={() => setRightOpen((o) => !o)}
              aria-label={rightOpen ? "收起关联面板" : "展开关联面板"}
              aria-pressed={rightOpen}
              className="inline-flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-xl text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            >
              <PanelRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        </div>

        {conflictError && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--status-warning-border)] bg-[var(--status-warning-soft)] px-4 py-2.5 text-xs text-[var(--status-warning)]"
          >
            <div className="flex min-w-0 items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{conflictError}</span>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              <Button
                variant="secondary"
                size="xs"
                onClick={() => {
                  if (navigator.clipboard?.writeText) {
                    void navigator.clipboard.writeText(draft);
                    pushToast({ title: "已复制本地草稿到剪贴板", tone: "info" });
                  }
                }}
              >
                备份草稿
              </Button>
              <Button
                variant="primary"
                size="xs"
                icon={<RefreshCw className="h-3 w-3" aria-hidden="true" />}
                onClick={() => void pageQuery.refetch()}
              >
                重载最新版
              </Button>
            </div>
          </div>
        )}

        <div className="flex min-h-0 flex-1 divide-x divide-[var(--border-subtle)] overflow-hidden">
          {(viewMode === "edit" || viewMode === "split") && (
            <textarea
              aria-label="Markdown 编辑器"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder="在此编写 Markdown，支持 $LaTeX$ 公式、```mermaid 图表与 [[wikilink]] 双链..."
              className="h-full w-full flex-1 resize-none bg-[var(--bg-canvas)]/55 p-6 font-mono text-xs leading-7 text-[var(--text-primary)] outline-none placeholder:text-[var(--text-muted)]"
            />
          )}
          {(viewMode === "preview" || viewMode === "split") && (
            <div className="h-full flex-1 overflow-y-auto px-8 py-8 lg:px-14">
              {pageQuery.isLoading ? (
                <div className="mx-auto max-w-[74ch]">
                  <SkeletonBlock lines={8} />
                </div>
              ) : draft ? (
                <article className="mx-auto max-w-[74ch]">
                  <MarkdownRenderer
                    content={draft}
                    kb={activeKb}
                    apiBaseUrl={connection?.baseUrl}
                    onWikilinkClick={(target) => navigateToWikiPage(target)}
                  />
                </article>
              ) : (
                <div className="mx-auto max-w-md py-12">
                  <EmptyState
                    icon={<BookOpen className="h-5 w-5" aria-hidden="true" />}
                    title="选择左侧笔记开始专注阅读"
                    description="支持 KaTeX 数学公式、Mermaid 架构图、Shiki 蓝白代码高亮与 [[wikilink]] 双链跳转。"
                  />
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Right Collapsible Outlinks / Backlinks / Source Revisions Card */}
      {rightOpen && (
        <aside
          aria-label="页面上下文与关联面板"
          className="ukb-card flex w-62 shrink-0 flex-col space-y-5 overflow-y-auto rounded-[20px] p-4 text-xs"
        >
          <section>
            <h2 className="mb-2.5 flex items-center justify-between text-[11px] font-semibold tracking-wider text-[var(--text-muted)] uppercase">
              <span className="inline-flex items-center gap-1.5">
                <Link2 className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                出链引用
              </span>
              <span className="font-mono tabular-nums">{linksQuery.data?.outlinks.length ?? 0}</span>
            </h2>
            {linksQuery.data?.outlinks.length ? (
              <div className="space-y-1.5">
                {linksQuery.data.outlinks.map((target) => (
                  <button
                    key={target}
                    type="button"
                    onClick={() => setActivePath(target)}
                    className="block w-full cursor-pointer truncate rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)]/70 px-3 py-1.5 text-left font-mono text-[11px] text-[var(--accent-text-soft)] transition-colors hover:bg-[var(--accent-soft)]"
                  >
                    [[{target}]]
                  </button>
                ))}
              </div>
            ) : (
              <p className="text-[11px] text-[var(--text-muted)]">无出链</p>
            )}
          </section>

          <section>
            <h2 className="mb-2.5 flex items-center justify-between text-[11px] font-semibold tracking-wider text-[var(--text-muted)] uppercase">
              <span>反向链接</span>
              <span className="font-mono tabular-nums">
                {linksQuery.data?.backlinks.length ?? 0}
              </span>
            </h2>
            {linksQuery.data?.backlinks.length ? (
              <div className="space-y-1.5">
                {linksQuery.data.backlinks.map((src) => (
                  <button
                    key={src}
                    type="button"
                    onClick={() => setActivePath(src.replace(/\.md$/i, ""))}
                    className="block w-full cursor-pointer truncate rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-3 py-1.5 text-left font-mono text-[11px] text-[var(--text-secondary)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                  >
                    {src}
                  </button>
                ))}
              </div>
            ) : (
              <p className="text-[11px] text-[var(--text-muted)]">尚无其他页面引用此页</p>
            )}
          </section>

          <section className="space-y-2 border-t border-[var(--border-subtle)] pt-4">
            <h2 className="text-[11px] font-semibold tracking-wider text-[var(--text-muted)] uppercase">
              来源与版本
            </h2>
            {pageQuery.data?.source_revision_ids?.length ? (
              <ul className="space-y-1 font-mono text-[11px] text-[var(--text-secondary)]">
                {pageQuery.data.source_revision_ids.map((rev) => (
                  <li
                    key={rev}
                    className="truncate rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/55 px-2.5 py-1.5"
                  >
                    {rev}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-[11px] text-[var(--text-muted)]">无绑定来源修订</p>
            )}

            {pageQuery.data && (
              <dl className="space-y-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/45 p-3 text-[11px]">
                <div className="flex justify-between gap-2">
                  <dt className="text-[var(--text-muted)]">版本</dt>
                  <dd className="truncate font-mono text-[var(--text-secondary)]">
                    {pageQuery.data.version?.slice(0, 10) || "—"}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-[var(--text-muted)]">有效性</dt>
                  <dd className="font-medium text-[var(--text-primary)]">
                    {pageQuery.data.validity}
                  </dd>
                </div>
              </dl>
            )}
          </section>
        </aside>
      )}
    </div>
  );
};
