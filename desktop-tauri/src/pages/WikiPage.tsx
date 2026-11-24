import React, { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeftRight,
  BookOpen,
  Edit3,
  Eye,
  Link2,
  RefreshCw,
  Save,
  Search,
} from "lucide-react";
import { ApiError, apiClient } from "../api/client";
import { MarkdownRenderer, stripFrontmatter } from "../components/MarkdownRenderer";
import { useAppStore } from "../store/useAppStore";

export const WikiPage: React.FC = () => {
  const { activeKb, selectedWikiPath, navigateToWikiPage, connection } = useAppStore();
  const [search, setSearch] = useState("");
  const [activePath, setActivePath] = useState<string | null>(selectedWikiPath);
  const [viewMode, setViewMode] = useState<"split" | "preview" | "edit">("split");
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const [conflictError, setConflictError] = useState<string | null>(null);

  useEffect(() => {
    if (selectedWikiPath) {
      setActivePath(selectedWikiPath);
    }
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
      { key: "summaries", label: "文档摘要 (summaries)", items: data.summaries },
      { key: "concepts", label: "核心概念 (concepts)", items: data.concepts },
      { key: "entities", label: "实体词条 (entities)", items: data.entities },
      { key: "reports", label: "报告 (reports)", items: data.reports },
    ];
    return groups.map((g) => ({
      ...g,
      items: g.items
        .map((name) => (name.includes("/") ? name.replace(/\.md$/i, "") : `${g.key}/${name.replace(/\.md$/i, "")}`))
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
      setDraft(stripFrontmatter(pageQuery.data.content));
      setConflictError(null);
      setSaveMessage(null);
    }
  }, [pageQuery.data]);

  const handleSave = async () => {
    if (!activeKb || !activePath || !pageQuery.data) return;
    if (!pageQuery.data.publication_id || !pageQuery.data.version) {
      setSaveMessage("当前页面缺少 publication_id 或 version，无法执行乐观锁保存。");
      return;
    }
    setSaving(true);
    setSaveMessage(null);
    setConflictError(null);
    try {
      const res = await apiClient.savePage({
        kb: activeKb,
        path: activePath,
        content: draft,
        publication_id: pageQuery.data.publication_id,
        version: pageQuery.data.version,
      });
      const ghostNotice =
        res.ghosts_stripped.length > 0
          ? `（已自动降级 ${res.ghosts_stripped.length} 个未定义双链：${res.ghosts_stripped.join(", ")}）`
          : "";
      setSaveMessage(`已保存页面 ${res.target}${ghostNotice}`);
      void pageQuery.refetch();
      void linksQuery.refetch();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setConflictError(
          "检测到页面版本冲突（后台编译或并发编辑已更新该页）。请点击“重新加载最新版”对比后再保存，您的草稿不会丢失。",
        );
      } else {
        setSaveMessage(err instanceof Error ? err.message : "保存失败");
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex h-full min-h-0 gap-4">
      {/* Left Column: Wiki Directory Tree */}
      <div className="flex w-64 shrink-0 flex-col rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900/70">
        <div className="border-b border-slate-200 p-3 dark:border-slate-800">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-400" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="检索 Wiki 页面..."
              className="w-full rounded-lg border border-slate-200 bg-slate-50 py-1.5 pl-8 pr-2.5 text-xs outline-none focus:border-sky-500 dark:border-slate-700 dark:bg-slate-950"
            />
          </div>
        </div>

        <div className="flex-1 space-y-3 overflow-y-auto p-2.5">
          {!activeKb ? (
            <p className="p-2 text-xs text-slate-500">请先选择一个知识库。</p>
          ) : sections.every((s) => s.items.length === 0) ? (
            <p className="p-2 text-xs text-slate-500">暂无 Wiki 页面，请先导入文档。</p>
          ) : (
            sections.map(
              (group) =>
                group.items.length > 0 && (
                  <div key={group.key}>
                    <div className="mb-1 px-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                      {group.label} ({group.items.length})
                    </div>
                    <div className="space-y-0.5">
                      {group.items.map((itemPath) => {
                        const label = itemPath.split("/").pop() ?? itemPath;
                        const selected = activePath === itemPath;
                        return (
                          <button
                            key={itemPath}
                            type="button"
                            onClick={() => setActivePath(itemPath)}
                            className={`flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs transition ${
                              selected
                                ? "bg-sky-500/15 font-medium text-sky-700 dark:text-sky-300"
                                : "text-slate-700 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800/70"
                            }`}
                          >
                            <BookOpen className="h-3.5 w-3.5 shrink-0 opacity-60" />
                            <span className="truncate">{label}</span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                ),
            )
          )}
        </div>
      </div>

      {/* Center Column: Split Markdown + KaTeX + Mermaid Editor */}
      <div className="flex min-w-0 flex-1 flex-col rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900/70">
        {/* Toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-2.5 dark:border-slate-800">
          <div className="min-w-0">
            <div className="truncate font-mono text-xs font-semibold">
              {activePath || "未选择页面"}
            </div>
            {pageQuery.data?.version && (
              <div className="text-[11px] text-slate-400">
                版本：{pageQuery.data.version.slice(0, 12)} · 状态：{pageQuery.data.validity}
              </div>
            )}
          </div>

          <div className="flex items-center gap-1.5">
            <div className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-0.5 text-xs dark:border-slate-700 dark:bg-slate-800">
              {(["preview", "split", "edit"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setViewMode(m)}
                  className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium ${
                    viewMode === m
                      ? "bg-white text-slate-900 shadow-2xs dark:bg-slate-700 dark:text-white"
                      : "text-slate-500"
                  }`}
                >
                  {m === "preview" ? (
                    <Eye className="h-3 w-3" />
                  ) : m === "edit" ? (
                    <Edit3 className="h-3 w-3" />
                  ) : (
                    <ArrowLeftRight className="h-3 w-3" />
                  )}
                  {m === "preview" ? "预览" : m === "edit" ? "编辑" : "分屏"}
                </button>
              ))}
            </div>

            <button
              type="button"
              onClick={() => void handleSave()}
              disabled={saving || !pageQuery.data}
              className="inline-flex items-center gap-1 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-40"
            >
              <Save className="h-3.5 w-3.5" />
              {saving ? "保存中..." : "保存"}
            </button>
          </div>
        </div>

        {/* Version Conflict Banner */}
        {conflictError && (
          <div className="flex items-center justify-between gap-2 border-b border-amber-500/30 bg-amber-500/10 px-4 py-2 text-xs text-amber-800 dark:text-amber-200">
            <div className="flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{conflictError}</span>
            </div>
            <button
              type="button"
              onClick={() => void pageQuery.refetch()}
              className="inline-flex shrink-0 items-center gap-1 rounded bg-amber-600 px-2.5 py-1 text-white"
            >
              <RefreshCw className="h-3 w-3" />
              重新加载最新版
            </button>
          </div>
        )}

        {saveMessage && (
          <div className="border-b border-emerald-500/30 bg-emerald-500/10 px-4 py-1.5 text-xs text-emerald-700 dark:text-emerald-300">
            {saveMessage}
          </div>
        )}

        {/* Editor / Preview Panes */}
        <div className="flex min-h-0 flex-1 divide-x divide-slate-200 overflow-hidden dark:divide-slate-800">
          {(viewMode === "edit" || viewMode === "split") && (
            <textarea
              aria-label="Markdown 编辑器"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder="在此编写 Markdown，支持 $LaTeX$ 公式、```mermaid 图表与 [[wikilink]] 双链..."
              className="h-full w-full flex-1 resize-none bg-transparent p-4 font-mono text-xs leading-relaxed outline-none"
            />
          )}
          {(viewMode === "preview" || viewMode === "split") && (
            <div className="h-full flex-1 overflow-y-auto p-5">
              {pageQuery.isLoading ? (
                <div className="text-xs text-slate-400">加载页面内容中...</div>
              ) : draft ? (
                <MarkdownRenderer
                  content={draft}
                  kb={activeKb}
                  apiBaseUrl={connection?.baseUrl}
                  onWikilinkClick={(target) => navigateToWikiPage(target)}
                />
              ) : (
                <div className="text-xs text-slate-400">选择左侧页面以查看渲染内容。</div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Right Column: Outlinks / Backlinks / Sources */}
      <div className="flex w-60 shrink-0 flex-col space-y-4 overflow-y-auto rounded-xl border border-slate-200 bg-white p-3.5 text-xs dark:border-slate-800 dark:bg-slate-900/70">
        <div>
          <h3 className="mb-2 flex items-center gap-1.5 font-semibold text-slate-700 dark:text-slate-200">
            <Link2 className="h-3.5 w-3.5 text-sky-500" />
            出链 ({linksQuery.data?.outlinks.length ?? 0})
          </h3>
          {linksQuery.data?.outlinks.length ? (
            <div className="space-y-1">
              {linksQuery.data.outlinks.map((target) => (
                <button
                  key={target}
                  type="button"
                  onClick={() => setActivePath(target)}
                  className="block w-full truncate rounded bg-slate-100 px-2 py-1 text-left font-mono text-[11px] text-sky-700 hover:bg-sky-500/15 dark:bg-slate-800 dark:text-sky-300"
                >
                  [[{target}]]
                </button>
              ))}
            </div>
          ) : (
            <p className="text-[11px] text-slate-400">无出链</p>
          )}
        </div>

        <div>
          <h3 className="mb-2 font-semibold text-slate-700 dark:text-slate-200">
            反向链接 ({linksQuery.data?.backlinks.length ?? 0})
          </h3>
          {linksQuery.data?.backlinks.length ? (
            <div className="space-y-1">
              {linksQuery.data.backlinks.map((src) => (
                <button
                  key={src}
                  type="button"
                  onClick={() => setActivePath(src.replace(/\.md$/i, ""))}
                  className="block w-full truncate rounded bg-slate-100 px-2 py-1 text-left font-mono text-[11px] hover:bg-slate-200 dark:bg-slate-800 dark:hover:bg-slate-700"
                >
                  {src}
                </button>
              ))}
            </div>
          ) : (
            <p className="text-[11px] text-slate-400">尚无其他页面引用此页</p>
          )}
        </div>

        <div>
          <h3 className="mb-2 font-semibold text-slate-700 dark:text-slate-200">来源修订</h3>
          {pageQuery.data?.source_revision_ids?.length ? (
            <ul className="space-y-1 font-mono text-[11px] text-slate-500">
              {pageQuery.data.source_revision_ids.map((rev) => (
                <li key={rev} className="truncate rounded bg-slate-50 px-2 py-1 dark:bg-slate-950">
                  {rev}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-[11px] text-slate-400">无绑定来源修订</p>
          )}
        </div>
      </div>
    </div>
  );
};
