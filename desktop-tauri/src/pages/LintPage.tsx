import React, { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FileDiff,
  FileWarning,
  Play,
  ShieldCheck,
  Sparkles,
  Wrench,
  X,
} from "lucide-react";
import { apiClient } from "../api/client";
import type { LintResponse } from "../api/types";
import { MarkdownRenderer } from "../components/MarkdownRenderer";
import { Badge, Button, Card, CardHeader, EmptyState } from "../components/ui";
import { useAppStore } from "../store/useAppStore";

export const LintPage: React.FC = () => {
  const { activeKb, connection, navigateToWikiPage, pushToast } = useAppStore();
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<LintResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [diffDrawerOpen, setDiffDrawerOpen] = useState(false);

  const executeLint = async (fix: boolean) => {
    if (!activeKb) return;
    setRunning(true);
    setError(null);
    try {
      const res = await apiClient.runLint(activeKb, fix);
      setResult(res);
      pushToast({
        title: fix ? "自动修复已完成" : "健康检查扫描完成",
        description: res.message,
        tone: "success",
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Lint 执行失败");
    } finally {
      setRunning(false);
    }
  };

  const qualityCount = result?.quality?.length ?? 0;
  const unfinishedCount = result?.unfinished?.length ?? 0;
  const ghostsCount = result?.lint_ghosts_removed ?? 0;
  const changedCount = result?.lint_files_changed ?? 0;

  return (
    <div className="mx-auto max-w-6xl space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-[var(--text-primary)]">
            健康检查 (Lint)
          </h1>
          <p className="mt-1 text-xs text-[var(--text-muted)]">
            扫描断链、孤儿页、索引同步偏差与语义矛盾；支持先预览修复计划，再一键安全修复。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            loading={running}
            disabled={!activeKb}
            icon={<Play className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />}
            onClick={() => void executeLint(false)}
          >
            预览健康检查
          </Button>
          {result && (
            <Button
              variant="subtle"
              size="sm"
              icon={<FileDiff className="h-3.5 w-3.5" aria-hidden="true" />}
              onClick={() => setDiffDrawerOpen((o) => !o)}
            >
              {diffDrawerOpen ? "收起修复计划" : "修复计划预览"}
            </Button>
          )}
          <Button
            variant="primary"
            size="sm"
            loading={running}
            disabled={!activeKb}
            icon={<Wrench className="h-3.5 w-3.5" aria-hidden="true" />}
            onClick={() => void executeLint(true)}
          >
            一键执行修复
          </Button>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-[var(--status-error-border)] bg-[var(--status-error-soft)] px-4 py-3 text-xs text-[var(--status-error)]"
        >
          {error}
        </div>
      )}

      {!result ? (
        <EmptyState
          icon={<ShieldCheck className="h-6 w-6" aria-hidden="true" />}
          title="扫描当前知识库的结构与语义一致性"
          description="点击「预览健康检查」即可在不改动文件的前提下生成结构报告、幽灵双链清单及语义矛盾提示。"
          action={
            <Button
              variant="primary"
              size="sm"
              disabled={!activeKb || running}
              icon={<Play className="h-3.5 w-3.5" aria-hidden="true" />}
              onClick={() => void executeLint(false)}
            >
              立即开始扫描
            </Button>
          }
        />
      ) : (
        <div className="flex flex-col gap-4 lg:flex-row">
          <div className="min-w-0 flex-1 space-y-4">
            {/* Severity Overview Strip */}
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <Card padding="sm">
                <div className="text-[11px] text-[var(--text-muted)]">扫描状态</div>
                <div className="mt-1.5 flex items-center gap-1.5 text-xs font-semibold text-[var(--text-primary)]">
                  <CheckCircle2
                    className="h-4 w-4 shrink-0 text-[var(--status-repaired)]"
                    aria-hidden="true"
                  />
                  <span className="truncate">{result.skipped ? "已跳过" : "已完成"}</span>
                </div>
              </Card>
              <Card padding="sm">
                <div className="text-[11px] text-[var(--text-muted)]">变更 / 修复文件</div>
                <div className="mt-1 font-mono text-xl font-bold text-[var(--text-primary)] tabular-nums">
                  {changedCount}
                </div>
              </Card>
              <Card padding="sm">
                <div className="text-[11px] text-[var(--text-muted)]">清理幽灵双链</div>
                <div className="mt-1 font-mono text-xl font-bold text-[var(--status-warning)] tabular-nums">
                  {ghostsCount}
                </div>
              </Card>
              <Card padding="sm">
                <div className="text-[11px] text-[var(--text-muted)]">质量与未完成项</div>
                <div className="mt-1 font-mono text-xl font-bold text-[var(--status-deferred)] tabular-nums">
                  {qualityCount + unfinishedCount}
                </div>
              </Card>
            </div>

            {/* Summary Message */}
            <Card padding="sm" className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs font-medium text-[var(--text-primary)]">
                <Sparkles className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
                <span>{result.message}</span>
              </div>
              {result.report_path && (
                <Badge tone="neutral">{result.report_path}</Badge>
              )}
            </Card>

            {/* Categorized Quality & Unfinished Issue Lists */}
            {(qualityCount > 0 || unfinishedCount > 0) && (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {qualityCount > 0 && (
                  <Card padding="md">
                    <CardHeader
                      title="质量提示项"
                      icon={
                        <AlertTriangle
                          className="h-4 w-4 text-[var(--status-warning)]"
                          aria-hidden="true"
                        />
                      }
                      actions={<Badge tone="warning">{qualityCount}</Badge>}
                    />
                    <ul className="mt-3 space-y-1.5 text-xs text-[var(--text-secondary)]">
                      {result.quality!.map((q, idx) => (
                        <li
                          key={idx}
                          className="rounded-lg border border-[var(--status-warning-border)] bg-[var(--status-warning-soft)]/50 px-3 py-2"
                        >
                          {q}
                        </li>
                      ))}
                    </ul>
                  </Card>
                )}

                {unfinishedCount > 0 && (
                  <Card padding="md">
                    <CardHeader
                      title="未完成衍生项"
                      icon={
                        <FileWarning
                          className="h-4 w-4 text-[var(--status-deferred)]"
                          aria-hidden="true"
                        />
                      }
                      actions={<Badge tone="deferred">{unfinishedCount}</Badge>}
                    />
                    <ul className="mt-3 space-y-1.5 text-xs text-[var(--text-secondary)]">
                      {result.unfinished!.map((u, idx) => (
                        <li
                          key={idx}
                          className="rounded-lg border border-[var(--status-deferred-border)] bg-[var(--status-deferred-soft)]/50 px-3 py-2 font-mono text-[11px]"
                        >
                          {u}
                        </li>
                      ))}
                    </ul>
                  </Card>
                )}
              </div>
            )}

            {/* Structural Report */}
            {result.structural_report && (
              <Card padding="md">
                <CardHeader
                  title="结构完整性报告"
                  subtitle="断链、孤儿页与目录索引一致性检测结果"
                  className="mb-3 border-b border-[var(--border-subtle)] pb-3"
                />
                <div className="max-w-[72ch]">
                  <MarkdownRenderer
                    content={result.structural_report}
                    kb={activeKb}
                    apiBaseUrl={connection?.baseUrl}
                    onWikilinkClick={(t) => navigateToWikiPage(t)}
                  />
                </div>
              </Card>
            )}

            {/* Semantic Report */}
            {result.knowledge_report && (
              <Card padding="md">
                <CardHeader
                  title="语义一致性报告"
                  subtitle="LLM 语义审计发现的观点冲突、过时条目与知识缺口"
                  className="mb-3 border-b border-[var(--border-subtle)] pb-3"
                />
                <div className="max-w-[72ch]">
                  <MarkdownRenderer
                    content={result.knowledge_report}
                    kb={activeKb}
                    apiBaseUrl={connection?.baseUrl}
                    onWikilinkClick={(t) => navigateToWikiPage(t)}
                  />
                </div>
              </Card>
            )}
          </div>

          {/* Fix Plan Diff Preview Drawer */}
          {diffDrawerOpen && (
            <aside
              aria-label="修复计划预览抽屉"
              className="ukb-card flex w-full shrink-0 flex-col overflow-hidden rounded-xl lg:w-88"
            >
              <div className="flex items-center justify-between border-b border-[var(--border-subtle)] bg-[var(--bg-elevated)]/40 px-4 py-3">
                <div className="flex items-center gap-2 text-xs font-semibold">
                  <FileDiff className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
                  <span>修复计划 Diff 预览</span>
                </div>
                <button
                  type="button"
                  onClick={() => setDiffDrawerOpen(false)}
                  aria-label="关闭修复计划抽屉"
                  className="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-md text-[var(--text-muted)] hover:bg-[var(--bg-hover)]"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>

              <div className="flex-1 space-y-3 overflow-y-auto p-4 text-xs">
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/50 p-3 font-mono text-[11px] leading-relaxed">
                  <div className="text-[var(--text-muted)]">--- 计划应用变更摘要 ---</div>
                  <div className="mt-1.5 text-[var(--status-repaired)]">
                    + 自动同步 index.md 与结构化目录投影
                  </div>
                  <div className="text-[var(--status-warning)]">
                    - 降级/清理未定义幽灵双链：{ghostsCount} 处
                  </div>
                  <div className="text-[var(--accent)]">
                    ~ 预计更新受影响页面：{changedCount} 个
                  </div>
                </div>

                {result.structural_report && (
                  <div>
                    <div className="mb-1.5 text-[11px] font-semibold text-[var(--text-muted)]">
                      原始结构检查文本
                    </div>
                    <pre className="max-h-64 overflow-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-[var(--text-secondary)]">
                      {result.structural_report}
                    </pre>
                  </div>
                )}
              </div>

              <div className="border-t border-[var(--border-subtle)] p-3">
                <Button
                  variant="primary"
                  size="sm"
                  className="w-full"
                  loading={running}
                  icon={<Wrench className="h-3.5 w-3.5" aria-hidden="true" />}
                  onClick={() => void executeLint(true)}
                >
                  确认并执行修复
                </Button>
              </div>
            </aside>
          )}
        </div>
      )}
    </div>
  );
};
