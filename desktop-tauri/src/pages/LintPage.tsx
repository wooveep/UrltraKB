import React, { useState } from "react";
import { CheckCircle2, Play, ShieldCheck, Wrench } from "lucide-react";
import { apiClient } from "../api/client";
import type { LintResponse } from "../api/types";
import { MarkdownRenderer } from "../components/MarkdownRenderer";
import { useAppStore } from "../store/useAppStore";

export const LintPage: React.FC = () => {
  const { activeKb, connection, navigateToWikiPage } = useAppStore();
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<LintResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const executeLint = async (fix: boolean) => {
    if (!activeKb) return;
    setRunning(true);
    setError(null);
    try {
      const res = await apiClient.runLint(activeKb, fix);
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Lint 执行失败");
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight">Wiki 健康检查（Lint）</h1>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            扫描断链、孤儿页、索引同步偏差及语义矛盾；支持先预览检查报告，再一键自动修复。
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={!activeKb || running}
            onClick={() => void executeLint(false)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-40 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          >
            <Play className="h-3.5 w-3.5 text-sky-500" />
            {running ? "检查中..." : "预览健康检查"}
          </button>
          <button
            type="button"
            disabled={!activeKb || running}
            onClick={() => void executeLint(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-40"
          >
            <Wrench className="h-3.5 w-3.5" />
            一键执行修复
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-600 dark:text-rose-300">
          {error}
        </div>
      )}

      {!result ? (
        <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 bg-white/70 py-16 text-center text-xs text-slate-500 dark:border-slate-800 dark:bg-slate-900/40">
          <ShieldCheck className="h-8 w-8 text-sky-500" />
          <p className="mt-2 font-medium text-slate-700 dark:text-slate-200">
            点击“预览健康检查”扫描当前知识库的结构与语义一致性
          </p>
        </div>
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-4 rounded-xl border border-slate-200 bg-white p-4 text-xs dark:border-slate-800 dark:bg-slate-900/70">
            <div className="flex items-center gap-2 font-medium">
              <CheckCircle2 className="h-4 w-4 text-emerald-500" />
              <span>{result.message}</span>
            </div>
            {result.lint_files_changed != null && (
              <span className="rounded-full bg-sky-500/15 px-2.5 py-0.5 text-sky-700 dark:text-sky-300">
                修复文件：{result.lint_files_changed}
              </span>
            )}
            {result.lint_ghosts_removed != null && (
              <span className="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-amber-700 dark:text-amber-300">
                清理幽灵双链：{result.lint_ghosts_removed}
              </span>
            )}
          </div>

          {result.structural_report && (
            <div className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900/70">
              <h2 className="mb-2 text-sm font-semibold">结构完整性报告</h2>
              <MarkdownRenderer
                content={result.structural_report}
                kb={activeKb}
                apiBaseUrl={connection?.baseUrl}
                onWikilinkClick={(t) => navigateToWikiPage(t)}
              />
            </div>
          )}

          {result.knowledge_report && (
            <div className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900/70">
              <h2 className="mb-2 text-sm font-semibold">语义一致性报告</h2>
              <MarkdownRenderer
                content={result.knowledge_report}
                kb={activeKb}
                apiBaseUrl={connection?.baseUrl}
                onWikilinkClick={(t) => navigateToWikiPage(t)}
              />
            </div>
          )}
        </div>
      )}
    </div>
  );
};
