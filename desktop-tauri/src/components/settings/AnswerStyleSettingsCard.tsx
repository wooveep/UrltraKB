import React from "react";
import { MessageSquareText, ShieldCheck, Sparkles, Zap } from "lucide-react";
import type { AnswerReasoningEffort, AnswerStyle } from "../../api/types";
import { Badge, Card, CardHeader, SegmentedControl, Select } from "../ui";

export interface AnswerStyleSettingsCardProps {
  answerStyle: AnswerStyle;
  onSelectAnswerStyle: (style: AnswerStyle) => void;
  answerTemperature: number | null;
  onSelectAnswerTemperature: (temp: number | null) => void;
  answerReasoningEffort: AnswerReasoningEffort;
  onSelectAnswerReasoningEffort: (effort: AnswerReasoningEffort) => void;
  sourceBadge?: string;
}

const STYLE_CARDS: Array<{
  value: AnswerStyle;
  title: string;
  badge: string;
  description: string;
  icon: React.ComponentType<{ className?: string }>;
}> = [
  {
    value: "natural",
    title: "自然顾问",
    badge: "默认推荐",
    description:
      "以业务与技术问题本身为主语直接作答，表达自然专业、轻标页码，不暴露内部路径与模板化免责小节。",
    icon: Sparkles,
  },
  {
    value: "concise",
    title: "精炼直给",
    badge: "高效速览",
    description: "1–3 段核心结论与关键参数，省去冗余铺垫，适合快速查规格、查配置与查数字。",
    icon: Zap,
  },
  {
    value: "audit",
    title: "严谨审计",
    badge: "高严谨度",
    description: "逐条绑定原文页码、适用条件与规范强度，显式区分事实与推导，适合标书/合规核对。",
    icon: ShieldCheck,
  },
];

const TEMPERATURE_OPTIONS = [
  { value: "__auto__", label: "自动（跟随模型默认，推荐）" },
  { value: "0.2", label: "0.2 · 稳健精准（偏事实复述）" },
  { value: "0.35", label: "0.35 · 均衡自然（推荐调优）" },
  { value: "0.5", label: "0.5 · 流畅表达（综合归纳）" },
  { value: "0.7", label: "0.7 · 开放发散（方案构思）" },
];

export const AnswerStyleSettingsCard: React.FC<AnswerStyleSettingsCardProps> = ({
  answerStyle,
  onSelectAnswerStyle,
  answerTemperature,
  onSelectAnswerTemperature,
  answerReasoningEffort,
  onSelectAnswerReasoningEffort,
  sourceBadge,
}) => {
  const tempValue =
    answerTemperature === null || answerTemperature === undefined
      ? "__auto__"
      : String(answerTemperature);
  const tempOptions =
    tempValue !== "__auto__" && !TEMPERATURE_OPTIONS.some((o) => o.value === tempValue)
      ? [...TEMPERATURE_OPTIONS, { value: tempValue, label: `${tempValue} · 自定义` }]
      : TEMPERATURE_OPTIONS;

  return (
    <Card padding="lg" className="space-y-5">
      <CardHeader
        title="问答风格与生成参数"
        subtitle="调整回答的表达风格与推理深度；无论哪种风格，底层均保持原文档防幻觉核验"
        icon={<MessageSquareText className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
        actions={
          sourceBadge ? (
            <Badge tone={sourceBadge === "kb" ? "accent" : "repaired"}>
              {sourceBadge === "kb"
                ? "当前库覆盖"
                : sourceBadge === "global"
                  ? "继承全局"
                  : "系统默认"}
            </Badge>
          ) : undefined
        }
      />

      {/* Answer Style Cards */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
        {STYLE_CARDS.map((card) => {
          const Icon = card.icon;
          const active = answerStyle === card.value;
          return (
            <button
              key={card.value}
              type="button"
              onClick={() => onSelectAnswerStyle(card.value)}
              aria-pressed={active}
              className={`ukb-surface-transition flex cursor-pointer items-start gap-3 rounded-[10px] border p-3.5 text-left ${
                active
                  ? "border-[var(--text-primary)] bg-[var(--bg-surface)]"
                  : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/45 hover:border-[var(--border-strong)] hover:bg-[var(--bg-surface)]"
              }`}
            >
              <Icon className="mt-0.5 h-4 w-4 shrink-0 text-[var(--accent)]" aria-hidden="true" />
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-1.5 text-sm font-semibold text-[var(--text-primary)]">
                  <span>{card.title}</span>
                  <Badge tone={active ? "accent" : "neutral"}>{card.badge}</Badge>
                </div>
                <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">
                  {card.description}
                </p>
              </div>
            </button>
          );
        })}
      </div>

      {/* Temperature + Reasoning Effort */}
      <div className="grid grid-cols-1 gap-4 border-t border-[var(--border-divider)] pt-4 md:grid-cols-2">
        <div className="space-y-1.5">
          <label
            htmlFor="answer-temperature-select"
            className="block text-sm font-semibold text-[var(--text-primary)]"
          >
            回答温度（Temperature）
          </label>
          <p className="text-xs text-[var(--text-muted)]">
            控制回答的自然度与确定性；纯推理模型（如 o3 / deepseek-reasoner）会自动跳过温度透传。
          </p>
          <Select
            id="answer-temperature-select"
            aria-label="回答温度"
            value={tempValue}
            options={tempOptions}
            onValueChange={(val) =>
              onSelectAnswerTemperature(val === "__auto__" ? null : Number(val))
            }
          />
        </div>

        <div className="space-y-1.5">
          <div className="text-sm font-semibold text-[var(--text-primary)]">问答推理深度</div>
          <p className="text-xs text-[var(--text-muted)]">
            推理型模型思考过深易产生冗长自检与慢响应；日常问答选「低」或「中」通常更自然干脆。
          </p>
          <SegmentedControl<AnswerReasoningEffort>
            label="问答推理深度"
            value={answerReasoningEffort}
            options={[
              { value: "default", label: "自动" },
              { value: "none", label: "关" },
              { value: "low", label: "低" },
              { value: "medium", label: "中" },
              { value: "high", label: "高" },
            ]}
            onChange={onSelectAnswerReasoningEffort}
          />
        </div>
      </div>
    </Card>
  );
};
