import React, { useMemo } from "react";
import {
  CheckCircle2,
  ChevronDown,
  Cpu,
  Globe,
  KeyRound,
  Languages,
  Play,
  Server,
  Sparkles,
  Wifi,
  XCircle,
} from "lucide-react";
import type { ConnectionTemplate } from "../../api/types";
import { Badge, Button, Card, CardHeader, Select, type SelectOption } from "../ui";

const DEFAULT_LANGUAGE_OPTIONS: SelectOption[] = [
  {
    value: "zh-CN",
    label: "简体中文 (zh-CN)",
    description: "默认中文知识编译、概念词条与溯源问答",
    group: "常用编译语言",
  },
  {
    value: "en-US",
    label: "English (en-US)",
    description: "English wiki summaries, entities, and citations",
    group: "常用编译语言",
  },
  {
    value: "zh-TW",
    label: "繁體中文 (zh-TW)",
    description: "繁體中文知識條目與概念摘要",
    group: "常用编译语言",
  },
  {
    value: "ja-JP",
    label: "日本語 (ja-JP)",
    description: "日本語での Wiki 生成と要約",
    group: "常用编译语言",
  },
];

export interface ProviderPreset {
  id: string;
  name: string;
  subtitle: string;
  model: string;
  baseUrl: string;
  badge?: string;
}

export const PROVIDER_PRESETS: ProviderPreset[] = [
  {
    id: "openai",
    name: "OpenAI",
    subtitle: "GPT-4.1 / o4-mini 官方接口",
    model: "openai/gpt-4.1-mini",
    baseUrl: "https://api.openai.com/v1",
    badge: "主流",
  },
  {
    id: "deepseek",
    name: "DeepSeek",
    subtitle: "高性价比中文推理与长文编译",
    model: "deepseek/deepseek-chat",
    baseUrl: "https://api.deepseek.com/v1",
    badge: "推荐",
  },
  {
    id: "claude",
    name: "Claude",
    subtitle: "Anthropic Claude 3.7 / 4 深度理解",
    model: "anthropic/claude-sonnet-4-20250514",
    baseUrl: "",
  },
  {
    id: "qwen",
    name: "通义千问",
    subtitle: "阿里云 DashScope OpenAI 兼容模式",
    model: "openai/qwen-plus",
    baseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1",
  },
  {
    id: "ollama",
    name: "Ollama 本地",
    subtitle: "本机私有化部署，零外网数据出境",
    model: "ollama/qwen2.5:14b",
    baseUrl: "http://127.0.0.1:11434/v1",
    badge: "离线",
  },
  {
    id: "custom",
    name: "自定义兼容网关",
    subtitle: "OpenRouter / OneAPI / 企业私有代理",
    model: "openai/your-model-name",
    baseUrl: "https://your-gateway.example.com/v1",
  },
];

export interface ModelSettingsPanelProps {
  scope: "global" | "kb";
  model: string;
  onModelChange: (val: string) => void;
  apiBase: string;
  onApiBaseChange: (val: string) => void;
  apiKey: string;
  onApiKeyChange: (val: string) => void;
  language: string;
  onLanguageChange: (val: string) => void;
  hasApiKey: boolean;
  sources?: Record<string, "kb" | "global" | "default">;
  templates: ConnectionTemplate[];
  testingModel: boolean;
  probeStatus: { ok: boolean; text: string; latencyMs?: number } | null;
  onTestModel: () => void;
}

function renderScopeBadge(source?: string): React.ReactNode {
  if (!source) return null;
  if (source === "kb") return <Badge tone="accent">当前库覆盖</Badge>;
  if (source === "global") return <Badge tone="repaired">继承全局</Badge>;
  return <Badge tone="neutral">系统默认</Badge>;
}

export const ModelSettingsPanel: React.FC<ModelSettingsPanelProps> = ({
  scope,
  model,
  onModelChange,
  apiBase,
  onApiBaseChange,
  apiKey,
  onApiKeyChange,
  language,
  onLanguageChange,
  hasApiKey,
  sources,
  templates,
  testingModel,
  probeStatus,
  onTestModel,
}) => {
  const detectSelectedPreset = (): string => {
    const m = model.toLowerCase();
    const b = apiBase.toLowerCase();
    if (m.includes("deepseek") || b.includes("deepseek")) return "deepseek";
    if (m.includes("anthropic") || m.includes("claude")) return "claude";
    if (m.includes("qwen") && b.includes("dashscope")) return "qwen";
    if (m.startsWith("ollama") || b.includes("11434")) return "ollama";
    if (m.startsWith("openai/gpt") && (!b || b.includes("openai.com"))) return "openai";
    return "custom";
  };

  const activePresetId = detectSelectedPreset();

  const languageOptions = useMemo<SelectOption[]>(() => {
    const trimmed = language.trim();
    if (!trimmed || DEFAULT_LANGUAGE_OPTIONS.some((opt) => opt.value === trimmed)) {
      return DEFAULT_LANGUAGE_OPTIONS;
    }
    return [
      { value: trimmed, label: `自定义 (${trimmed})`, group: "当前配置" },
      ...DEFAULT_LANGUAGE_OPTIONS,
    ];
  }, [language]);

  const applyPreset = (preset: ProviderPreset) => {
    onModelChange(preset.model);
    onApiBaseChange(preset.baseUrl);
  };

  return (
    <div className="space-y-5">
      {/* Visual Mainstream Provider Quick Cards */}
      <Card padding="lg" className="space-y-4">
        <CardHeader
          title="选择模型供应商"
          subtitle="点击主流供应商卡片自动填充推荐 Base URL 与模型模板，底层通过 LiteLLM 协议统一接入"
          icon={<Sparkles className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
          actions={renderScopeBadge(sources?.model ?? (scope === "global" ? "global" : undefined))}
        />

        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 xl:grid-cols-3">
          {PROVIDER_PRESETS.map((preset) => {
            const selected = activePresetId === preset.id;
            return (
              <button
                key={preset.id}
                type="button"
                onClick={() => applyPreset(preset)}
                aria-pressed={selected}
                className={`ukb-surface-transition group flex cursor-pointer flex-col items-start rounded-2xl border p-4 text-left ${
                  selected
                    ? "border-[var(--accent-border)] bg-[var(--bg-surface)] shadow-[var(--shadow-card)] ring-2 ring-[var(--accent-soft)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/45 hover:border-[var(--border-strong)] hover:bg-[var(--bg-surface)]"
                }`}
              >
                <div className="flex w-full items-center justify-between gap-2">
                  <div className="flex items-center gap-2.5">
                    <span
                      className={`flex h-8 w-8 items-center justify-center rounded-xl text-sm font-medium ${
                        selected
                          ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                          : "bg-[var(--bg-surface)] text-[var(--text-secondary)] shadow-[var(--shadow-xs)]"
                      }`}
                    >
                      {preset.id === "ollama" ? (
                        <Server className="h-4 w-4" aria-hidden="true" />
                      ) : preset.id === "custom" ? (
                        <Globe className="h-4 w-4" aria-hidden="true" />
                      ) : (
                        <Cpu className="h-4 w-4" aria-hidden="true" />
                      )}
                    </span>
                    <span className="text-sm font-semibold text-[var(--text-primary)]">
                      {preset.name}
                    </span>
                  </div>
                  {selected ? (
                    <CheckCircle2 className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
                  ) : preset.badge ? (
                    <Badge tone="neutral">{preset.badge}</Badge>
                  ) : null}
                </div>
                <p className="mt-2 text-[0.8125rem] font-normal leading-normal text-[var(--text-muted)]">
                  {preset.subtitle}
                </p>
              </button>
            );
          })}
        </div>

        {templates.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 border-t border-[var(--border-divider)] pt-3.5">
            <span className="text-xs font-medium text-[var(--text-muted)]">服务端预设：</span>
            {templates.map((tpl) => (
              <button
                key={tpl.name}
                type="button"
                title={tpl.explanation}
                onClick={() => {
                  if (tpl.model) onModelChange(tpl.model);
                  if (tpl.base_url !== undefined) onApiBaseChange(tpl.base_url ?? "");
                }}
                className="cursor-pointer rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-1 text-xs font-medium text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
              >
                {tpl.name}
              </button>
            ))}
          </div>
        )}
      </Card>

      {/* Clean Credentials + Model + Output Language + Live Connection Test */}
      <Card padding="lg" className="space-y-4">
        <CardHeader
          title="连接凭证与实时测试"
          subtitle="API Key 保存在本地仅当前用户可读 (0600)，接口永不回传明文"
          icon={<KeyRound className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
          actions={
            <Badge tone={hasApiKey ? "repaired" : "warning"} dot>
              {hasApiKey ? "本地仅当前用户可读 (0600)" : "尚未配置密钥"}
            </Badge>
          }
        />

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div>
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <label htmlFor="cfg-model" className="text-sm font-medium text-[var(--text-primary)]">
                模型标识 (LiteLLM)
              </label>
              {renderScopeBadge(sources?.model)}
            </div>
            <input
              id="cfg-model"
              type="text"
              value={model}
              onChange={(e) => onModelChange(e.target.value)}
              placeholder="openai/gpt-4.1-mini 或 deepseek/deepseek-chat"
              className="ukb-field min-h-9 w-full rounded-[10px] px-3.5 py-2 font-mono text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
          </div>

          <div>
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <label htmlFor="cfg-apikey" className="text-sm font-medium text-[var(--text-primary)]">
                API Key（留空保持已有密钥）
              </label>
            </div>
            <input
              id="cfg-apikey"
              type="password"
              autoComplete="off"
              value={apiKey}
              onChange={(e) => onApiKeyChange(e.target.value)}
              placeholder={hasApiKey ? "••••••••••••（留空保持不变）" : "sk-..."}
              className="ukb-field min-h-9 w-full rounded-[10px] px-3.5 py-2 font-mono text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
          </div>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div>
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <label
                id="cfg-lang-label"
                htmlFor="cfg-lang"
                className="text-sm font-medium text-[var(--text-primary)]"
              >
                知识库编译输出语言
              </label>
              {renderScopeBadge(sources?.language)}
            </div>
            <Select
              id="cfg-lang"
              data-testid="settings-language-select"
              ariaLabelledBy="cfg-lang-label"
              leadingIcon={<Languages className="h-4 w-4" />}
              value={language}
              onValueChange={onLanguageChange}
              options={languageOptions}
            />
          </div>

          <div>
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <label htmlFor="cfg-apibase" className="text-sm font-medium text-[var(--text-primary)]">
                自定义 API Base URL（可选）
              </label>
              {renderScopeBadge(sources?.openai_api_base)}
            </div>
            <input
              id="cfg-apibase"
              type="text"
              value={apiBase}
              onChange={(e) => onApiBaseChange(e.target.value)}
              placeholder="https://api.openai.com/v1"
              className="ukb-field min-h-9 w-full rounded-[10px] px-3.5 py-2 font-mono text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
          </div>
        </div>

        {/* Unified Neutral Connection Test Strip with Delicate Semantic Accent */}
        <div
          className={`flex flex-wrap items-center justify-between gap-3 rounded-2xl px-4 py-3.5 ${
            probeStatus
              ? `ukb-semantic-card ${probeStatus.ok ? "ukb-semantic-repaired" : "ukb-semantic-error"}`
              : "bg-[var(--bg-elevated)]/55"
          }`}
        >
          <div className="flex min-w-0 items-center gap-2.5 text-sm">
            {testingModel ? (
              <>
                <span className="h-2.5 w-2.5 rounded-full bg-[var(--accent)] ukb-motion-pulse" />
                <span className="font-medium text-[var(--accent-text-soft)]">
                  正在向模型端点发送实时连通性探针...
                </span>
              </>
            ) : probeStatus ? (
              <>
                {probeStatus.ok ? (
                  <CheckCircle2
                    className="h-4 w-4 shrink-0 text-[var(--status-repaired)]"
                    aria-hidden="true"
                  />
                ) : (
                  <XCircle
                    className="h-4 w-4 shrink-0 text-[var(--status-error)]"
                    aria-hidden="true"
                  />
                )}
                <span className="font-medium text-[var(--text-primary)]">{probeStatus.text}</span>
                {probeStatus.latencyMs != null && (
                  <Badge tone="neutral">{probeStatus.latencyMs} ms</Badge>
                )}
              </>
            ) : (
              <>
                <Wifi className="h-4 w-4 shrink-0 text-[var(--text-muted)]" aria-hidden="true" />
                <span className="text-[0.8125rem] text-[var(--text-muted)]">
                  填写模型或密钥后无需先保存，点击右侧按钮即可以当前表单草稿实时测连
                </span>
              </>
            )}
          </div>

          <Button
            variant="secondary"
            size="sm"
            loading={testingModel}
            icon={<Play className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
            onClick={onTestModel}
          >
            测试连接
          </Button>
        </div>

        {/* Collapsible LiteLLM Protocol Reference */}
        <details className="rounded-2xl bg-[var(--bg-elevated)]/45 text-[0.8125rem]">
          <summary className="flex cursor-pointer list-none items-center justify-between px-4 py-3 font-medium text-[var(--text-secondary)]">
            <span>LiteLLM 路由与环境继承说明</span>
            <ChevronDown className="h-4 w-4 text-[var(--text-muted)]" aria-hidden="true" />
          </summary>
          <div className="border-t border-[var(--border-divider)] px-4 py-3 leading-relaxed text-[var(--text-muted)]">
            当前作用域配置优先级为：当前库覆盖 &gt; 全局默认 &gt; 环境变量。支持所有 OpenAI 兼容网关、DeepSeek、Anthropic 与本地 Ollama 实例。
          </div>
        </details>
      </Card>
    </div>
  );
};
