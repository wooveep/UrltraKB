import React from "react";
import { ArrowRight, CheckCircle2, FolderOpen, KeyRound, Sparkles } from "lucide-react";
import { Badge, Button } from "./ui";

export interface ColdStartGuideCardProps {
  hasActiveKb: boolean;
  activeKb?: string;
  hasModelKey: boolean;
  onSelectOrCreateKb: () => void;
  onConfigureModel: () => void;
}

export const ColdStartGuideCard: React.FC<ColdStartGuideCardProps> = ({
  hasActiveKb,
  activeKb,
  hasModelKey,
  onSelectOrCreateKb,
  onConfigureModel,
}) => {
  const completedCount = (hasActiveKb ? 1 : 0) + (hasModelKey ? 1 : 0);

  return (
    <section
      aria-label="首次使用快速引导"
      data-testid="cold-start-guide-card"
      className="ukb-frosted rounded-[22px] p-5 sm:p-6"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent)]">
            <Sparkles className="h-4 w-4" aria-hidden="true" />
          </span>
          <div>
            <h2 className="text-[0.9375rem] font-semibold tracking-[-0.01em] text-[var(--text-primary)]">
              2 步开启本地 AI 知识库
            </h2>
            <p className="text-[0.8125rem] text-[var(--text-muted)]">
              零静默写入：仅在您确认目录与模型后才开始读写与编译
            </p>
          </div>
        </div>
        <Badge tone={completedCount === 2 ? "repaired" : "accent"} dot>
          已完成 {completedCount} / 2 步
        </Badge>
      </div>

      <div className="mt-4 grid grid-cols-1 gap-3.5 sm:grid-cols-2">
        {/* Step 1: Choose local folder to create/open KB */}
        <div
          className={`ukb-surface-transition flex flex-col justify-between gap-3.5 rounded-2xl border p-4 ${
            hasActiveKb
              ? "border-[var(--border-subtle)] bg-[var(--bg-surface)]/80"
              : "border-[var(--accent-border)] bg-[var(--bg-surface)] shadow-[var(--shadow-xs)]"
          }`}
        >
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold tracking-wide text-[var(--accent-text-soft)]">
                <span className="flex h-5 w-5 items-center justify-center rounded-full bg-[var(--accent-soft)] font-mono">
                  1
                </span>
                第一步 · 知识库目录
              </span>
              {hasActiveKb ? (
                <Badge tone="repaired" icon={<CheckCircle2 className="h-3 w-3" aria-hidden="true" />}>
                  已就绪
                </Badge>
              ) : (
                <Badge tone="warning">待完成</Badge>
              )}
            </div>
            <div className="text-sm font-semibold text-[var(--text-primary)]">
              {hasActiveKb ? `当前知识库：${activeKb}` : "选择本地文件夹创建 / 打开知识库"}
            </div>
            <p className="text-[0.8125rem] leading-normal text-[var(--text-muted)]">
              {hasActiveKb
                ? "已挂载工作区，您也可以随时切换或新建其他本地知识库目录。"
                : "显式指定存放位置，UltraKB 绝不在隐藏目录中暗自建库。"}
            </p>
          </div>

          <div>
            <Button
              variant={hasActiveKb ? "secondary" : "primary"}
              size="sm"
              icon={<FolderOpen className="h-4 w-4" aria-hidden="true" />}
              onClick={onSelectOrCreateKb}
            >
              {hasActiveKb ? "切换或新建目录" : "选择本地文件夹"}
            </Button>
          </div>
        </div>

        {/* Step 2: Configure Model API Key or Local Ollama */}
        <div
          className={`ukb-surface-transition flex flex-col justify-between gap-3.5 rounded-2xl border p-4 ${
            hasModelKey
              ? "border-[var(--border-subtle)] bg-[var(--bg-surface)]/80"
              : "border-[var(--accent-border)] bg-[var(--bg-surface)] shadow-[var(--shadow-xs)]"
          }`}
        >
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold tracking-wide text-[var(--accent-text-soft)]">
                <span className="flex h-5 w-5 items-center justify-center rounded-full bg-[var(--accent-soft)] font-mono">
                  2
                </span>
                第二步 · 模型连接
              </span>
              {hasModelKey ? (
                <Badge tone="repaired" icon={<CheckCircle2 className="h-3 w-3" aria-hidden="true" />}>
                  已配置
                </Badge>
              ) : (
                <Badge tone="warning">待完成</Badge>
              )}
            </div>
            <div className="text-sm font-semibold text-[var(--text-primary)]">
              配置模型 API Key 或本地 Ollama
            </div>
            <p className="text-[0.8125rem] leading-normal text-[var(--text-muted)]">
              支持 DeepSeek、OpenAI、Claude、通义千问及本地 Ollama，填完草稿即可免保存直接测连。
            </p>
          </div>

          <div>
            <Button
              variant={hasModelKey ? "secondary" : "primary"}
              size="sm"
              icon={<KeyRound className="h-4 w-4" aria-hidden="true" />}
              onClick={onConfigureModel}
            >
              <span>{hasModelKey ? "查看模型设置" : "前往配置模型"}</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          </div>
        </div>
      </div>
    </section>
  );
};
