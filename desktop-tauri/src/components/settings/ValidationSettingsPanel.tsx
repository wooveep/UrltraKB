import React from "react";
import * as Switch from "@radix-ui/react-switch";
import { Check, CheckCircle2, ShieldAlert, ShieldCheck } from "lucide-react";
import type { ValidationMode } from "../../api/types";
import { Badge, Card, CardHeader } from "../ui";

export interface ValidationSettingsPanelProps {
  validationMode: ValidationMode;
  onSelectMode: (mode: ValidationMode) => void;
  allowPartial: boolean;
  onAllowPartialChange: (val: boolean) => void;
  llmDisambig: boolean;
  onLlmDisambigChange: (val: boolean) => void;
  policySource?: string;
}

const LENIENT_FEATURES = [
  "自动修复轻微 JSON / YAML 格式偏差，不中断整批入库",
  "未定义幽灵双链自动降级为纯文本并记录至诊断面板",
  "单页编译失败转入「待补衍生页」，支持一键断点单页补跑",
];

const STRICT_FEATURES = [
  "全量 Schema 与 YAML Frontmatter 强门禁校验",
  "严格双链白名单断言，拒绝任何未注册引用目标",
  "适用于高合规出版审计与零容错知识归档流水线",
];

export const ValidationSettingsPanel: React.FC<ValidationSettingsPanelProps> = ({
  validationMode,
  onSelectMode,
  allowPartial,
  onAllowPartialChange,
  llmDisambig,
  onLlmDisambigChange,
  policySource,
}) => {
  return (
    <Card padding="lg" className="space-y-5">
      <CardHeader
        title="导入与容错校验策略"
        subtitle="平衡大模型编译成功率与严格合规性；右侧徽标显示当前是全局默认还是当前库覆盖"
        icon={<ShieldCheck className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
        actions={
          policySource ? (
            <Badge tone={policySource === "kb" ? "accent" : "repaired"}>
              {policySource === "kb"
                ? "当前库覆盖"
                : policySource === "global"
                  ? "继承全局"
                  : "系统默认"}
            </Badge>
          ) : null
        }
      />

      {/* Side-by-side Large Comparison Cards */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <button
          type="button"
          onClick={() => onSelectMode("lenient")}
          aria-pressed={validationMode === "lenient"}
          className={`ukb-surface-transition flex cursor-pointer flex-col rounded-2xl border p-5 text-left ${
            validationMode === "lenient"
              ? "ukb-semantic-card ukb-semantic-accent ring-2 ring-[var(--accent-soft)]"
              : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/40 hover:border-[var(--border-strong)] hover:bg-[var(--bg-surface)]"
          }`}
        >
          <div className="flex w-full items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent-text-soft)]">
                <ShieldCheck className="h-4.5 w-4.5" aria-hidden="true" />
              </span>
              <div>
                <div className="flex items-center gap-2 text-base font-semibold tracking-[-0.01em] text-[var(--text-primary)]">
                  <span>智能容错</span>
                  <Badge tone="accent">推荐</Badge>
                </div>
                <div className="font-mono text-xs text-[var(--text-muted)]">mode = lenient</div>
              </div>
            </div>
            {validationMode === "lenient" && (
              <CheckCircle2 className="h-5 w-5 text-[var(--accent)]" aria-hidden="true" />
            )}
          </div>

          <ul className="mt-4 space-y-2.5 text-sm text-[var(--text-secondary)]">
            {LENIENT_FEATURES.map((item) => (
              <li key={item} className="flex items-start gap-2">
                <Check
                  className="mt-0.5 h-4 w-4 shrink-0 text-[var(--accent)]"
                  aria-hidden="true"
                />
                <span className="leading-relaxed">{item}</span>
              </li>
            ))}
          </ul>
        </button>

        <button
          type="button"
          onClick={() => onSelectMode("strict")}
          aria-pressed={validationMode === "strict"}
          className={`ukb-surface-transition flex cursor-pointer flex-col rounded-2xl border p-5 text-left ${
            validationMode === "strict"
              ? "ukb-semantic-card ukb-semantic-warning ring-2 ring-[var(--status-warning-soft)]"
              : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/40 hover:border-[var(--border-strong)] hover:bg-[var(--bg-surface)]"
          }`}
        >
          <div className="flex w-full items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-[var(--status-warning-soft)] text-[var(--status-warning)]">
                <ShieldAlert className="h-4.5 w-4.5" aria-hidden="true" />
              </span>
              <div>
                <div className="flex items-center gap-2 text-base font-semibold tracking-[-0.01em] text-[var(--text-primary)]">
                  <span>严格审计</span>
                  <Badge tone="warning">合规</Badge>
                </div>
                <div className="font-mono text-xs text-[var(--text-muted)]">mode = strict</div>
              </div>
            </div>
            {validationMode === "strict" && (
              <CheckCircle2 className="h-5 w-5 text-[var(--status-warning)]" aria-hidden="true" />
            )}
          </div>

          <ul className="mt-4 space-y-2.5 text-sm text-[var(--text-secondary)]">
            {STRICT_FEATURES.map((item) => (
              <li key={item} className="flex items-start gap-2">
                <Check
                  className="mt-0.5 h-4 w-4 shrink-0 text-[var(--status-warning)]"
                  aria-hidden="true"
                />
                <span className="leading-relaxed">{item}</span>
              </li>
            ))}
          </ul>
        </button>
      </div>

      {/* Fine-grained Switches */}
      <div className="space-y-4 border-t border-[var(--border-divider)] pt-4 text-sm">
        <div className="flex items-center justify-between gap-4">
          <div>
            <div className="font-semibold text-[var(--text-primary)]">
              允许部分发布 (PARTIAL_PUBLISHED)
            </div>
            <div className="mt-0.5 text-[0.8125rem] font-normal leading-normal text-[var(--text-muted)]">
              个别概念或实体页编译失败时先发布摘要与已成功页面，失败页转入待补队列。
            </div>
          </div>
          <Switch.Root
            checked={allowPartial}
            onCheckedChange={onAllowPartialChange}
            aria-label="允许部分发布"
            className="relative h-6 w-11 shrink-0 cursor-pointer rounded-full bg-[var(--border-strong)] transition-colors data-[state=checked]:bg-[var(--accent)]"
          >
            <Switch.Thumb className="block h-5 w-5 translate-x-0.5 rounded-full bg-white shadow-xs transition-transform data-[state=checked]:translate-x-5.5" />
          </Switch.Root>
        </div>

        <div className="flex items-center justify-between gap-4">
          <div>
            <div className="font-semibold text-[var(--text-primary)]">
              启用多轮 LLM 双链消歧（高级）
            </div>
            <div className="mt-0.5 text-[0.8125rem] font-normal leading-normal text-[var(--text-muted)]">
              默认关闭以节省 Token；开启后遇到未匹配双链会尝试在全目录中智能消歧。
            </div>
          </div>
          <Switch.Root
            checked={llmDisambig}
            onCheckedChange={onLlmDisambigChange}
            aria-label="启用多轮 LLM 双链消歧"
            className="relative h-6 w-11 shrink-0 cursor-pointer rounded-full bg-[var(--border-strong)] transition-colors data-[state=checked]:bg-[var(--accent)]"
          >
            <Switch.Thumb className="block h-5 w-5 translate-x-0.5 rounded-full bg-white shadow-xs transition-transform data-[state=checked]:translate-x-5.5" />
          </Switch.Root>
        </div>
      </div>
    </Card>
  );
};
