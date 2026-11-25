import React from "react";
import { Gauge, Sparkles, Zap } from "lucide-react";
import type { ModelProviderRecord } from "../../api/providerTypes";
import type { CompileProfile, IndexReasoningEffort } from "../../api/types";
import { Badge, Card, CardHeader, SegmentedControl, Select } from "../ui";

export type ConcurrencyTier = "conservative" | "standard" | "fast";

export const CONCURRENCY_PRESETS: Record<
  ConcurrencyTier,
  {
    label: string;
    concurrency: number;
    summaryConcurrency: number;
    hint: string;
  }
> = {
  conservative: {
    label: "保守 (3)",
    concurrency: 3,
    summaryConcurrency: 2,
    hint: "适合低限流免费额度或弱网关，并发稳定不易触发 429",
  },
  standard: {
    label: "标准 (6 · 推荐)",
    concurrency: 6,
    summaryConcurrency: 4,
    hint: "吞吐与质量均衡，配合 AIMD 自适应限流遇 429 自动降速",
  },
  fast: {
    label: "高速 (10)",
    concurrency: 10,
    summaryConcurrency: 6,
    hint: "适合高配私有网关 / 企业级 API，最大化长文档并发吞吐",
  },
};

export function inferConcurrencyTier(concurrency: number): ConcurrencyTier {
  if (concurrency <= 3) return "conservative";
  if (concurrency >= 8) return "fast";
  return "standard";
}

export interface PerformanceSettingsCardProps {
  concurrencyTier: ConcurrencyTier;
  onSelectConcurrencyTier: (tier: ConcurrencyTier) => void;
  compileProfile: CompileProfile;
  onSelectCompileProfile: (profile: CompileProfile) => void;
  indexModel: string;
  onSelectIndexModel: (model: string) => void;
  indexReasoningEffort: IndexReasoningEffort;
  onSelectIndexReasoningEffort: (effort: IndexReasoningEffort) => void;
  providers: ModelProviderRecord[];
  sourceBadge?: string;
}

export const PerformanceSettingsCard: React.FC<PerformanceSettingsCardProps> = ({
  concurrencyTier,
  onSelectConcurrencyTier,
  compileProfile,
  onSelectCompileProfile,
  indexModel,
  onSelectIndexModel,
  indexReasoningEffort,
  onSelectIndexReasoningEffort,
  providers,
  sourceBadge,
}) => {
  const preset = CONCURRENCY_PRESETS[concurrencyTier];
  const activeProvider = providers.find((p) => p.is_active) ?? providers[0];
  const modelOptions = [
    { value: "__inherit__", label: "跟随主模型（默认）" },
    ...(activeProvider?.models ?? []).map((m) => {
      const qualified =
        activeProvider.id === "openai" || activeProvider.api_protocol === "openai-completions"
          ? m.id.includes("/")
            ? m.id
            : `openai/${m.id}`
          : m.id.includes("/")
            ? m.id
            : `${activeProvider.id}/${m.id}`;
      return {
        value: qualified,
        label: m.name && m.name !== m.id ? `${m.name} (${m.id})` : m.id,
      };
    }),
  ];

  // Ensure a custom persisted indexModel still renders in the Select even if not in active provider list
  if (indexModel && !modelOptions.some((o) => o.value === indexModel)) {
    modelOptions.push({ value: indexModel, label: indexModel });
  }

  return (
    <Card padding="lg" className="space-y-5">
      <CardHeader
        title="长文档导入性能与并发控制"
        subtitle="长 PDF 优先复用内嵌书签目录（零 LLM 开销），其余阶段通过 AIMD 自适应限流并发加速"
        icon={<Gauge className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
        actions={
          <div className="flex items-center gap-2">
            <Badge tone="accent">AIMD 限流保护</Badge>
            {sourceBadge ? (
              <Badge tone={sourceBadge === "kb" ? "accent" : "repaired"}>
                {sourceBadge === "kb"
                  ? "当前库覆盖"
                  : sourceBadge === "global"
                    ? "继承全局"
                    : "系统默认"}
              </Badge>
            ) : null}
          </div>
        }
      />

      {/* Concurrency Tier */}
      <div className="space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-sm font-semibold text-[var(--text-primary)]">并发加速档位</div>
            <div className="mt-0.5 text-[0.8125rem] text-[var(--text-muted)]">{preset.hint}</div>
          </div>
          <SegmentedControl<ConcurrencyTier>
            label="并发加速档位"
            value={concurrencyTier}
            options={[
              { value: "conservative", label: CONCURRENCY_PRESETS.conservative.label },
              { value: "standard", label: CONCURRENCY_PRESETS.standard.label },
              { value: "fast", label: CONCURRENCY_PRESETS.fast.label },
            ]}
            onChange={onSelectConcurrencyTier}
          />
        </div>
        <div className="flex flex-wrap gap-3 text-xs text-[var(--text-muted)]">
          <span>
            全局槽位上限：<strong className="text-[var(--text-secondary)]">{preset.concurrency}</strong>
          </span>
          <span>
            摘要窗口并发：
            <strong className="text-[var(--text-secondary)]">{preset.summaryConcurrency}</strong>
          </span>
          <span>
            概念/实体并发：<strong className="text-[var(--text-secondary)]">{preset.concurrency}</strong>
          </span>
        </div>
      </div>

      {/* Compile Profile */}
      <div className="grid grid-cols-1 gap-3 border-t border-[var(--border-divider)] pt-4 md:grid-cols-2">
        <button
          type="button"
          onClick={() => onSelectCompileProfile("standard")}
          aria-pressed={compileProfile === "standard"}
          className={`ukb-surface-transition flex cursor-pointer items-start gap-3 rounded-2xl border p-4 text-left ${
            compileProfile === "standard"
              ? "ukb-semantic-card ukb-semantic-accent ring-2 ring-[var(--accent-soft)]"
              : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/40 hover:border-[var(--border-strong)] hover:bg-[var(--bg-surface)]"
          }`}
        >
          <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent-text-soft)]">
            <Sparkles className="h-4 w-4" aria-hidden="true" />
          </span>
          <div>
            <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
              <span>标准完整编译</span>
              <Badge tone="accent">质量优先</Badge>
            </div>
            <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">
              全量生成文档摘要、概念页与实体图谱，适合核心手册与深度问答知识库。
            </p>
          </div>
        </button>

        <button
          type="button"
          onClick={() => onSelectCompileProfile("fast")}
          aria-pressed={compileProfile === "fast"}
          className={`ukb-surface-transition flex cursor-pointer items-start gap-3 rounded-2xl border p-4 text-left ${
            compileProfile === "fast"
              ? "ukb-semantic-card ukb-semantic-accent ring-2 ring-[var(--accent-soft)]"
              : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/40 hover:border-[var(--border-strong)] hover:bg-[var(--bg-surface)]"
          }`}
        >
          <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[var(--status-info-soft,var(--accent-soft))] text-[var(--accent-text-soft)]">
            <Zap className="h-4 w-4" aria-hidden="true" />
          </span>
          <div>
            <div className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
              <span>极速预览编译</span>
              <Badge tone="repaired">提速 2-3x</Badge>
            </div>
            <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">
              保留完整文档摘要与低推理目录索引，精简次要概念/实体页数量，适合大批量资料快速建库。
            </p>
          </div>
        </button>
      </div>

      {/* Index Model + Reasoning Effort */}
      <div className="grid grid-cols-1 gap-4 border-t border-[var(--border-divider)] pt-4 md:grid-cols-2">
        <div className="space-y-1.5">
          <label
            htmlFor="index-model-select"
            className="block text-sm font-semibold text-[var(--text-primary)]"
          >
            目录索引专用模型（可选）
          </label>
          <p className="text-xs text-[var(--text-muted)]">
            为 PageIndex 目录摘要与无书签页探测指定轻量快模型，主模型专注深度编译与问答。
          </p>
          <Select
            id="index-model-select"
            aria-label="目录索引专用模型"
            value={indexModel || "__inherit__"}
            options={modelOptions}
            onValueChange={(val) => onSelectIndexModel(val === "__inherit__" ? "" : val)}
          />
        </div>

        <div className="space-y-1.5">
          <div className="text-sm font-semibold text-[var(--text-primary)]">
            目录索引推理深度
          </div>
          <p className="text-xs text-[var(--text-muted)]">
            面对推理型模型（如 DeepSeek R1/V4）处理机械目录扫描时，降低推理深度可显著缩短耗时。
          </p>
          <SegmentedControl<IndexReasoningEffort>
            label="目录索引推理深度"
            value={indexReasoningEffort}
            options={[
              { value: "default", label: "自动" },
              { value: "low", label: "低推理加速" },
              { value: "none", label: "关闭思考" },
            ]}
            onChange={onSelectIndexReasoningEffort}
          />
        </div>
      </div>
    </Card>
  );
};
