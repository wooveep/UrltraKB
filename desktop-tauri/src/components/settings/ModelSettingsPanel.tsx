import React from "react";
import {
  CheckCircle2,
  ChevronDown,
  Cpu,
  Globe,
  KeyRound,
  Play,
  Server,
  Sparkles,
  Wifi,
  XCircle,
} from "lucide-react";
import type { ConnectionTemplate } from "../../api/types";
import { Badge, Button, Card, CardHeader } from "../ui";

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

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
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
                  <div className="flex items-center gap-2">
                    <span
                      className={`flex h-7 w-7 items-center justify-center rounded-xl text-xs font-bold ${
                        selected
                          ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                          : "bg-[var(--bg-surface)] text-[var(--text-secondary)] shadow-[var(--shadow-xs)]"
                      }`}
                    >
                      {preset.id === "ollama" ? (
                        <Server className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : preset.id === "custom" ? (
                        <Globe className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : (
                        <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                    </span>
                    <span className="text-xs font-semibold text-[var(--text-primary)]">
                      {preset.name}
                    </span>
                  </div>
                  {selected ? (
                    <CheckCircle2 className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
                  ) : preset.badge ? (
                    <Badge tone="neutral">{preset.badge}</Badge>
                  ) : null}
                </div>
                <p className="mt-2 text-[11px] leading-relaxed text-[var(--text-muted)]">
                  {preset.subtitle}
                </p>
              </button>
            );
          })}
        </div>

        {templates.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 border-t border-[var(--border-subtle)] pt-3">
            <span className="text-[11px] font-medium text-[var(--text-muted)]">服务端预设：</span>
            {templates.map((tpl) => (
              <button
                key={tpl.name}
                type="button"
                title={tpl.explanation}
                onClick={() => {
                  if (tpl.model) onModelChange(tpl.model);
                  if (tpl.base_url !== undefined) onApiBaseChange(tpl.base_url ?? "");
                }}
                className="cursor-pointer rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
              >
                {tpl.name}
              </button>
            ))}
          </div>
        )}
      </Card>

      {/* Clean Credentials + Model + Prominent Azure Test Connection */}
      <Card padding="lg" className="space-y-4">
        <CardHeader
          title="连接凭证与实时测试"
          subtitle="API Key 仅加密保存在本地配置中，服务端接口永不回传明文"
          icon={<KeyRound className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
          actions={
            <Badge tone={hasApiKey ? "repaired" : "warning"} dot>
              {hasApiKey ? "密钥已加密存储" : "尚未配置密钥"}
            </Badge>
          }
        />

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div>
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <label htmlFor="cfg-model" className="text-xs font-medium text-[var(--text-primary)]">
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
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-3.5 py-2.5 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
          </div>

          <div>
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <label htmlFor="cfg-apikey" className="text-xs font-medium text-[var(--text-primary)]">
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
              className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-3.5 py-2.5 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
          </div>
        </div>

        {/* Unified Neutral Connection Test Strip with Delicate Semantic Accent */}
        <div
          className={`flex flex-wrap items-center justify-between gap-3 rounded-2xl px-4 py-3 ${
            probeStatus
              ? `ukb-semantic-card ${probeStatus.ok ? "ukb-semantic-repaired" : "ukb-semantic-error"}`
              : "border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/55"
          }`}
        >
          <div className="flex min-w-0 items-center gap-2.5 text-xs">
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
                <span className="text-[var(--text-muted)]">
                  保存配置后点击右侧按钮即时验证模型连通性与响应延迟
                </span>
              </>
            )}
          </div>

          <Button
            variant="secondary"
            size="sm"
            loading={testingModel}
            icon={<Play className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />}
            onClick={onTestModel}
          >
            测试连接
          </Button>
        </div>

        {/* Collapsible Advanced Parameters */}
        <details className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/35 text-xs">
          <summary className="flex cursor-pointer list-none items-center justify-between px-4 py-3 font-medium text-[var(--text-secondary)]">
            <span>高级端点与语言参数（可选）</span>
            <ChevronDown className="h-3.5 w-3.5 text-[var(--text-muted)]" aria-hidden="true" />
          </summary>
          <div className="grid grid-cols-1 gap-4 border-t border-[var(--border-subtle)] p-4 md:grid-cols-2">
            <div>
              <div className="mb-1.5 flex items-center justify-between gap-2">
                <label htmlFor="cfg-apibase" className="text-xs font-medium">
                  自定义 API Base URL
                </label>
                {renderScopeBadge(sources?.openai_api_base)}
              </div>
              <input
                id="cfg-apibase"
                type="text"
                value={apiBase}
                onChange={(e) => onApiBaseChange(e.target.value)}
                placeholder="https://api.openai.com/v1"
                className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
              />
            </div>

            <div>
              <div className="mb-1.5 flex items-center justify-between gap-2">
                <label htmlFor="cfg-lang" className="text-xs font-medium">
                  知识库编译输出语言
                </label>
                {renderScopeBadge(sources?.language)}
              </div>
              <input
                id="cfg-lang"
                type="text"
                value={language}
                onChange={(e) => onLanguageChange(e.target.value)}
                className="w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)]"
              />
            </div>
          </div>
        </details>
      </Card>
    </div>
  );
};
