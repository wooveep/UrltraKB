import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FileDiff,
  FileText,
  FileWarning,
  Play,
  ShieldCheck,
  Wrench,
  X,
} from "lucide-react";
import { apiClient } from "../api/client";
import type { LintResponse } from "../api/types";
import { TurnErrorRow } from "../components/chat/TurnErrorRow";
import { MarkdownRenderer } from "../components/MarkdownRenderer";
import { Badge, Button, Card, CardHeader, EmptyState } from "../components/ui";
import { useAppStore } from "../store/useAppStore";
import {
  formatFriendlyError,
  type FriendlyErrorInfo,
  type RecoveryActionKind,
} from "../utils/friendlyErrors";

export const LintPage: React.FC = () => {
  const {
    activeKb,
    connection,
    setActiveNav,
    setConnection,
    setKbRepairOpen,
    navigateToWikiPage,
    pushToast,
  } = useAppStore();
  const [running, setRunning] = useState(false);
  const [recovering, setRecovering] = useState(false);
  const [lastFixAttempt, setLastFixAttempt] = useState(false);
  const [result, setResult] = useState<LintResponse | null>(null);
  const [error, setError] = useState<FriendlyErrorInfo | null>(null);
  const [diffDrawerOpen, setDiffDrawerOpen] = useState(false);

  useEffect(() => {
    setResult(null);
    setError(null);
    setDiffDrawerOpen(false);
  }, [activeKb]);

  const executeLint = async (fix: boolean) => {
    if (!activeKb) return;
    setRunning(true);
    setLastFixAttempt(fix);
    setError(null);
    try {
      const res = await apiClient.runLint(activeKb, fix);
      setResult(res);
      pushToast({
        title: fix ? "健康修复已完成" : "知识库体检扫描完成",
        description: res.message,
        tone: "success",
      });
    } catch (err) {
      setError(
        formatFriendlyError(err, {
          activeKb,
          sidecarOnline: connection?.online,
        }),
      );
    } finally {
      setRunning(false);
    }
  };

  const handleRecoveryAction = async (action: RecoveryActionKind) => {
    if (action === "repair_kb") {
      setKbRepairOpen(true);
    } else if (action === "open_settings") {
      setActiveNav("settings");
    } else if (action === "restart_sidecar") {
      setRecovering(true);
      try {
        const next = await apiClient.restartSidecar();
        setConnection(next);
        if (next.online) {
          setError(null);
          pushToast({ title: `Sidecar 已恢复在线 (:${next.port})`, tone: "success" });
        }
      } finally {
        setRecovering(false);
      }
    } else if (action === "retry") {
      void executeLint(lastFixAttempt);
    }
  };

  const qualityCount = result?.quality?.length ?? 0;
  const unfinishedCount = result?.unfinished?.length ?? 0;
  const ghostsCount = result?.lint_ghosts_removed ?? 0;
  const changedCount = result?.lint_files_changed ?? 0;
  const healthScore = Math.max(
    40,
    100 - qualityCount * 5 - unfinishedCount * 7 - ghostsCount * 3,
  );

  return (
    <div className="mx-auto max-w-6xl space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[1.375rem] font-semibold tracking-[-0.015em] text-[var(--text-primary)]">
            知识库健康检查
          </h1>
          <p className="mt-1 text-sm font-normal text-[var(--text-muted)]">
            扫描断链、孤儿页、索引同步偏差与语义冲突，支持预览修复计划后一键安全修复。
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
            扫描体检
          </Button>
          {result && (
            <Button
              variant="subtle"
              size="sm"
              icon={<FileDiff className="h-3.5 w-3.5" aria-hidden="true" />}
              onClick={() => setDiffDrawerOpen((o) => !o)}
            >
              {diffDrawerOpen ? "收起修复预览" : "修复计划预览"}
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
            一键自动修复
          </Button>
        </div>
      </div>

      {error && (
        <TurnErrorRow
          error={error}
          recovering={recovering || running}
          testId="lint-error-banner"
          onAction={(action) => void handleRecoveryAction(action)}
        />
      )}

      {!result ? (
        <EmptyState
          icon={<ShieldCheck className="h-6 w-6" aria-hidden="true" />}
          title="对当前知识库执行结构与语义体检"
          description="点击「扫描体检」在不改动任何文件的前提下评估健康得分，并生成可预览的自动修复方案。"
          action={
            <Button
              variant="primary"
              size="sm"
              disabled={!activeKb || running}
              icon={<Play className="h-4 w-4" aria-hidden="true" />}
              onClick={() => void executeLint(false)}
            >
              立即开始扫描
            </Button>
          }
        />
      ) : (
        <div className="flex flex-col gap-4 lg:flex-row">
          <div className="min-w-0 flex-1 space-y-4">
            {/* Health Score Overview Strip */}
            <div className="grid grid-cols-2 gap-3.5 sm:grid-cols-4">
              <Card padding="sm">
                <div className="text-[0.8125rem] font-medium text-[var(--text-muted)]">
                  健康综合评分
                </div>
                <div className="mt-1.5 flex items-baseline gap-1.5">
                  <span className="font-mono text-2xl font-semibold text-[var(--accent)] tabular-nums">
                    {healthScore}
                  </span>
                  <span className="text-[0.8125rem] text-[var(--text-muted)]">/ 100</span>
                </div>
              </Card>
              <Card padding="sm">
                <div className="text-[0.8125rem] font-medium text-[var(--text-muted)]">
                  变更 / 修复文件
                </div>
                <div className="mt-1.5 font-mono text-2xl font-semibold text-[var(--text-primary)] tabular-nums">
                  {changedCount}
                </div>
              </Card>
              <Card padding="sm">
                <div className="text-[0.8125rem] font-medium text-[var(--text-muted)]">
                  幽灵双链清理
                </div>
                <div className="mt-1.5 font-mono text-2xl font-semibold text-[var(--status-warning)] tabular-nums">
                  {ghostsCount}
                </div>
              </Card>
              <Card padding="sm">
                <div className="text-[0.8125rem] font-medium text-[var(--text-muted)]">
                  待优化条目
                </div>
                <div className="mt-1.5 font-mono text-2xl font-semibold text-[var(--status-deferred)] tabular-nums">
                  {qualityCount + unfinishedCount}
                </div>
              </Card>
            </div>

            <Card padding="sm" className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-sm font-medium text-[var(--text-primary)]">
                <CheckCircle2
                  className="h-4 w-4 shrink-0 text-[var(--status-repaired)]"
                  aria-hidden="true"
                />
                <span>{result.message}</span>
              </div>
              {result.report_path && <Badge tone="accent">{result.report_path}</Badge>}
            </Card>

            {(qualityCount > 0 || unfinishedCount > 0) && (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {qualityCount > 0 && (
                  <Card padding="md">
                    <CardHeader
                      title="质量优化建议"
                      icon={
                        <AlertTriangle
                          className="h-4 w-4 text-[var(--status-warning)]"
                          aria-hidden="true"
                        />
                      }
                      actions={<Badge tone="warning">{qualityCount}</Badge>}
                    />
                    <ul className="mt-3 space-y-2 text-sm text-[var(--text-secondary)]">
                      {result.quality!.map((q, idx) => (
                        <li
                          key={idx}
                          className="ukb-semantic-card ukb-semantic-warning rounded-xl px-3.5 py-2.5"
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
                      title="待补衍生条目"
                      icon={
                        <FileWarning
                          className="h-4 w-4 text-[var(--status-deferred)]"
                          aria-hidden="true"
                        />
                      }
                      actions={<Badge tone="deferred">{unfinishedCount}</Badge>}
                    />
                    <ul className="mt-3 space-y-2 text-sm text-[var(--text-secondary)]">
                      {result.unfinished!.map((u, idx) => (
                        <li
                          key={idx}
                          className="ukb-semantic-card ukb-semantic-deferred rounded-xl px-3.5 py-2.5 font-mono text-[0.8125rem]"
                        >
                          {u}
                        </li>
                      ))}
                    </ul>
                  </Card>
                )}
              </div>
            )}

            {result.structural_report && (
              <Card padding="md">
                <CardHeader
                  title="结构完整性报告"
                  subtitle="断链、孤儿页与目录索引同步检测"
                  icon={<FileText className="h-4 w-4 text-[var(--text-secondary)]" aria-hidden="true" />}
                  className="mb-3 border-b border-[var(--border-divider)] pb-3"
                />
                <div className="max-w-[74ch]">
                  <MarkdownRenderer
                    content={result.structural_report}
                    kb={activeKb}
                    apiBaseUrl={connection?.baseUrl}
                    onWikilinkClick={(t) => navigateToWikiPage(t)}
                  />
                </div>
              </Card>
            )}

            {result.knowledge_report && (
              <Card padding="md">
                <CardHeader
                  title="语义一致性审计"
                  subtitle="观点冲突、过时描述与知识缺口分析"
                  className="mb-3 border-b border-[var(--border-divider)] pb-3"
                />
                <div className="max-w-[74ch]">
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

          {diffDrawerOpen && (
            <aside
              aria-label="修复计划预览抽屉"
              className="ukb-frosted flex w-full shrink-0 flex-col overflow-hidden rounded-[20px] lg:w-92"
            >
              <div className="flex items-center justify-between border-b border-[var(--border-divider)] px-4 py-3.5">
                <div className="flex items-center gap-2 text-sm font-semibold">
                  <FileDiff className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
                  <span>修复计划 Diff 预览</span>
                </div>
                <button
                  type="button"
                  onClick={() => setDiffDrawerOpen(false)}
                  aria-label="关闭修复计划抽屉"
                  className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-xl text-[var(--text-muted)] hover:bg-[var(--bg-hover)]"
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              </div>

              <div className="flex-1 space-y-3 overflow-y-auto p-4 text-sm">
                <div className="rounded-xl bg-[var(--bg-elevated)]/65 p-3.5 font-mono text-[0.8125rem] leading-relaxed">
                  <div className="text-[var(--text-muted)]">--- 计划应用变更 ---</div>
                  <div className="mt-1.5 text-[var(--status-repaired)]">
                    + 同步 index.md 与目录结构投影
                  </div>
                  <div className="text-[var(--status-warning)]">
                    - 清理未定义幽灵双链：{ghostsCount} 处
                  </div>
                  <div className="text-[var(--accent-text-soft)]">
                    ~ 预计更新受影响页面：{changedCount} 个
                  </div>
                </div>
                {result.structural_report && (
                  <pre className="max-h-64 overflow-auto rounded-xl bg-[var(--bg-canvas)]/70 p-3 font-mono text-[0.8125rem] leading-relaxed whitespace-pre-wrap text-[var(--text-secondary)]">
                    {result.structural_report}
                  </pre>
                )}
              </div>

              <div className="border-t border-[var(--border-divider)] p-4">
                <Button
                  variant="primary"
                  size="sm"
                  className="w-full"
                  loading={running}
                  icon={<Wrench className="h-4 w-4" aria-hidden="true" />}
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
