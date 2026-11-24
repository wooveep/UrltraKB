import React, { useEffect, useState } from "react";
import * as Switch from "@radix-ui/react-switch";
import { useQuery } from "@tanstack/react-query";
import {
  CheckCircle2,
  Cpu,
  FileStack,
  Globe,
  HardDrive,
  Play,
  Radar,
  Save,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { apiClient } from "../api/client";
import type { ParserProviderStatus, ValidationMode } from "../api/types";
import { Badge, Button, Card, CardHeader, type BadgeTone } from "../components/ui";
import { useAppStore } from "../store/useAppStore";

const DEFAULT_PARSERS: ParserProviderStatus[] = [
  {
    provider_id: "builtin_light",
    capabilities: {
      provider_id: "builtin_light",
      display_name: "内置轻量解析器 (PyMuPDF + MarkItDown)",
      extensions: [".pdf", ".docx", ".pptx", ".xlsx", ".md", ".txt", ".html"],
      supports_layout_pdf: true,
      supports_ocr: false,
      requires_network: false,
      priority: 100,
    },
    available: true,
    health: "available",
    reason: "开箱即用，零重型外部依赖",
  },
  {
    provider_id: "local_libreoffice",
    capabilities: {
      provider_id: "local_libreoffice",
      display_name: "本机 LibreOffice（可选增强）",
      extensions: [".doc", ".docx", ".ppt", ".pptx"],
      supports_layout_pdf: true,
      supports_ocr: false,
      requires_network: false,
      priority: 80,
    },
    available: false,
    health: "disabled",
    reason: "自动探测本机安装，失败自动降级内置轻量层",
  },
  {
    provider_id: "mineru_api",
    capabilities: {
      provider_id: "mineru_api",
      display_name: "MinerU API（学术双栏 / 复杂公式）",
      extensions: [".pdf"],
      supports_layout_pdf: true,
      supports_ocr: true,
      requires_network: true,
      priority: 50,
    },
    available: false,
    health: "disabled",
    reason: "需配置端点与密钥",
  },
  {
    provider_id: "docling_serve",
    capabilities: {
      provider_id: "docling_serve",
      display_name: "Docling Serve（高精度版面与表格）",
      extensions: [".pdf", ".docx", ".pptx"],
      supports_layout_pdf: true,
      supports_ocr: true,
      requires_network: true,
      priority: 60,
    },
    available: false,
    health: "disabled",
    reason: "需配置本地或远端 Docling Serve URL",
  },
  {
    provider_id: "vlm_ocr",
    capabilities: {
      provider_id: "vlm_ocr",
      display_name: "VLM-OCR（扫描件 / 手写图像识别）",
      extensions: [".pdf", ".png", ".jpg", ".webp"],
      supports_layout_pdf: false,
      supports_ocr: true,
      requires_network: true,
      priority: 70,
    },
    available: false,
    health: "disabled",
    reason: "支持 Mistral OCR / Qwen-VL / Gemini 兼容端点",
  },
];

type SettingsSection = "model" | "validation" | "parsers";

function renderInheritanceBadge(source?: string): React.ReactNode {
  if (!source) return null;
  if (source === "kb") return <Badge tone="accent">本库覆盖</Badge>;
  if (source === "global") return <Badge tone="repaired">继承全局</Badge>;
  return <Badge tone="neutral">系统默认</Badge>;
}

function parserHealthTone(health: ParserProviderStatus["health"]): BadgeTone {
  if (health === "available") return "repaired";
  if (health === "degraded") return "warning";
  if (health === "unavailable") return "error";
  return "neutral";
}

export const SettingsPage: React.FC = () => {
  const { activeKb, pushToast } = useAppStore();
  const [section, setSection] = useState<SettingsSection>("model");
  const [scope, setScope] = useState<"global" | "kb">(activeKb ? "kb" : "global");
  const [model, setModel] = useState("");
  const [apiBase, setApiBase] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [language, setLanguage] = useState("zh-CN");
  const [validationMode, setValidationMode] = useState<ValidationMode>("lenient");
  const [allowPartial, setAllowPartial] = useState(true);
  const [llmDisambig, setLlmDisambig] = useState(false);

  const [testingModel, setTestingModel] = useState(false);
  const [saving, setSaving] = useState(false);
  const [probeStatus, setProbeStatus] = useState<{ ok: boolean; text: string } | null>(null);
  const [probingParserId, setProbingParserId] = useState<string | null>(null);
  const [parserEndpoints, setParserEndpoints] = useState<Record<string, string>>({});

  const globalQuery = useQuery({
    queryKey: ["global-config"],
    queryFn: () => apiClient.getGlobalConfig(),
    retry: false,
  });

  const kbQuery = useQuery({
    queryKey: ["kb-config", activeKb],
    queryFn: () => apiClient.getKbConfig(activeKb),
    enabled: Boolean(activeKb && scope === "kb"),
    retry: false,
  });

  const policyQuery = useQuery({
    queryKey: ["validation-policy", scope === "kb" ? activeKb : "global"],
    queryFn: () => apiClient.getValidationSettings(scope === "kb" ? activeKb : undefined),
    retry: false,
  });

  const templatesQuery = useQuery({
    queryKey: ["connection-templates"],
    queryFn: () => apiClient.listConnectionTemplates(),
    retry: false,
  });

  const parsersQuery = useQuery({
    queryKey: ["parsers", scope === "kb" ? activeKb : "global"],
    queryFn: () => apiClient.listParserProviders(scope === "kb" ? activeKb : undefined),
    retry: false,
  });

  useEffect(() => {
    const cfg = scope === "kb" ? kbQuery.data : globalQuery.data;
    if (cfg) {
      setModel(cfg.model || "");
      setApiBase(cfg.openai_api_base || "");
      setLanguage(cfg.language || "zh-CN");
    }
  }, [scope, kbQuery.data, globalQuery.data]);

  useEffect(() => {
    if (policyQuery.data) {
      setValidationMode(policyQuery.data.policy.mode);
      setAllowPartial(policyQuery.data.policy.allow_partial_publish);
      setLlmDisambig(policyQuery.data.policy.enable_llm_link_disambiguation);
    }
  }, [policyQuery.data]);

  const handleSaveConfig = async () => {
    setSaving(true);
    try {
      if (scope === "kb" && activeKb) {
        await apiClient.patchKbConfig({
          kb: activeKb,
          config: { model: model || undefined, language },
          openai_api_base: apiBase || null,
          ...(apiKey ? { api_key: apiKey } : {}),
        });
      } else {
        await apiClient.patchGlobalConfig({
          config: { model: model || undefined, language },
          openai_api_base: apiBase || null,
          ...(apiKey ? { api_key: apiKey } : {}),
        });
      }
      await apiClient
        .updateValidationSettings({
          kb: scope === "kb" ? activeKb : undefined,
          mode: validationMode,
          allow_partial_publish: allowPartial,
          enable_llm_link_disambiguation: llmDisambig,
        })
        .catch(() => undefined);

      setApiKey("");
      pushToast({ title: "设置与校验策略已保存", tone: "success" });
      void globalQuery.refetch();
      void kbQuery.refetch();
      void policyQuery.refetch();
    } catch (err) {
      pushToast({
        title: "保存配置失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setSaving(false);
    }
  };

  const handleTestModel = async () => {
    setTestingModel(true);
    setProbeStatus(null);
    try {
      const res = await apiClient.testModelConnection({
        kb: scope === "kb" ? activeKb : undefined,
      });
      setProbeStatus({
        ok: res.state === "passed",
        text: `${res.state === "passed" ? "连通成功" : "连通失败"}：${res.message}`,
      });
    } catch (err) {
      setProbeStatus({
        ok: false,
        text: err instanceof Error ? err.message : "模型连通测试失败",
      });
    } finally {
      setTestingModel(false);
    }
  };

  const handleProbeParser = async (providerId: string) => {
    setProbingParserId(providerId);
    try {
      const res = await apiClient.probeParser(providerId, {
        kb: scope === "kb" ? activeKb : undefined,
        endpoint: parserEndpoints[providerId] || undefined,
      });
      pushToast({
        title: `解析器 ${providerId} 探活：${res.health}`,
        description: res.reason || (res.latency_ms != null ? `延迟 ${res.latency_ms} ms` : undefined),
        tone: res.available ? "success" : "warning",
      });
      void parsersQuery.refetch();
    } catch (err) {
      pushToast({
        title: `探活 ${providerId} 失败`,
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setProbingParserId(null);
    }
  };

  const parsers =
    parsersQuery.data?.providers && parsersQuery.data.providers.length > 0
      ? parsersQuery.data.providers
      : DEFAULT_PARSERS;

  const sources = scope === "kb" ? kbQuery.data?.sources : undefined;

  return (
    <div className="mx-auto max-w-6xl space-y-5 pb-10">
      {/* Header + Scope Switcher */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-[var(--text-primary)]">设置中心</h1>
          <p className="mt-1 text-xs text-[var(--text-muted)]">
            统一管理全局默认与本库继承覆盖配置、导入校验严格度模式及可插拔文档解析器。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div
            role="group"
            aria-label="配置作用域"
            className="inline-flex rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-1 text-xs"
          >
            <button
              type="button"
              onClick={() => setScope("global")}
              aria-pressed={scope === "global"}
              className={`cursor-pointer rounded-lg px-3 py-1.5 font-medium transition-colors ${
                scope === "global"
                  ? "bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-2xs"
                  : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
              }`}
            >
              全局默认
            </button>
            <button
              type="button"
              disabled={!activeKb}
              onClick={() => setScope("kb")}
              aria-pressed={scope === "kb"}
              className={`cursor-pointer rounded-lg px-3 py-1.5 font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
                scope === "kb"
                  ? "bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-2xs"
                  : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
              }`}
            >
              本库覆盖 ({activeKb || "未选"})
            </button>
          </div>

          <Button
            variant="primary"
            size="sm"
            loading={saving}
            icon={<Save className="h-3.5 w-3.5" aria-hidden="true" />}
            onClick={() => void handleSaveConfig()}
          >
            保存全部设置
          </Button>
        </div>
      </div>

      {/* Two-Column Settings Layout */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Left Sticky Section Navigation */}
        <nav
          aria-label="设置分类导航"
          className="space-y-1 lg:col-span-3"
        >
          {(
            [
              {
                id: "model" as SettingsSection,
                label: "模型连接与模板",
                desc: "LiteLLM / API Base / 密钥",
                icon: Cpu,
              },
              {
                id: "validation" as SettingsSection,
                label: "校验严格度策略",
                desc: "宽松容错 vs 严格审计",
                icon: ShieldCheck,
              },
              {
                id: "parsers" as SettingsSection,
                label: "文档解析器 Provider",
                desc: "内置轻量层 / MinerU / OCR",
                icon: FileStack,
              },
            ] as const
          ).map(({ id, label, desc, icon: Icon }) => {
            const active = section === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => setSection(id)}
                aria-current={active ? "true" : undefined}
                className={`flex w-full cursor-pointer items-start gap-2.5 rounded-xl border px-3 py-2.5 text-left transition-colors ${
                  active
                    ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]"
                    : "border-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                }`}
              >
                <Icon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <div className="min-w-0">
                  <div className="text-xs font-semibold">{label}</div>
                  <div className="mt-0.5 truncate text-[11px] opacity-75">{desc}</div>
                </div>
              </button>
            );
          })}

          <div className="mt-4 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/55 p-3 text-[11px] leading-relaxed text-[var(--text-muted)]">
            <div className="mb-1.5 font-semibold text-[var(--text-secondary)]">继承徽标说明</div>
            <div className="flex flex-wrap gap-1.5">
              <Badge tone="accent">本库覆盖</Badge>
              <Badge tone="repaired">继承全局</Badge>
              <Badge tone="neutral">系统默认</Badge>
            </div>
          </div>
        </nav>

        {/* Right Settings Content Panels */}
        <div className="space-y-5 lg:col-span-9">
          {/* 1. Model Connection & Presets */}
          {section === "model" && (
            <Card padding="lg" className="space-y-4">
              <CardHeader
                title="模型连接与预设模板"
                subtitle="通过 LiteLLM 协议兼容 OpenAI / DeepSeek / Anthropic / Gemini 及本地 Ollama 端点"
                icon={<Cpu className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
                actions={renderInheritanceBadge(sources?.model ?? (scope === "global" ? "global" : undefined))}
              />

              {(templatesQuery.data?.templates ?? []).length > 0 && (
                <div>
                  <div className="mb-1.5 text-[11px] font-medium text-[var(--text-muted)]">
                    快捷连接预设
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {templatesQuery.data?.templates.map((tpl) => (
                      <button
                        key={tpl.name}
                        type="button"
                        title={tpl.explanation}
                        onClick={() => {
                          if (tpl.model) setModel(tpl.model);
                          if (tpl.base_url !== undefined) {
                            setApiBase(tpl.base_url ?? "");
                          }
                        }}
                        className="cursor-pointer rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/70 px-2.5 py-1 text-xs font-medium text-[var(--text-secondary)] transition-colors hover:border-[var(--accent-border)] hover:text-[var(--accent)]"
                      >
                        {tpl.name}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div>
                  <div className="mb-1.5 flex items-center justify-between gap-2">
                    <label htmlFor="cfg-model" className="text-xs font-medium">
                      模型名称 (LiteLLM)
                    </label>
                    {renderInheritanceBadge(sources?.model)}
                  </div>
                  <input
                    id="cfg-model"
                    type="text"
                    value={model}
                    onChange={(e) => setModel(e.target.value)}
                    placeholder="openai/gpt-4.1-mini 或 deepseek/deepseek-chat"
                    className="w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 py-2 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                  />
                </div>

                <div>
                  <div className="mb-1.5 flex items-center justify-between gap-2">
                    <label htmlFor="cfg-apibase" className="text-xs font-medium">
                      自定义 API Base URL（可选）
                    </label>
                    {renderInheritanceBadge(sources?.openai_api_base)}
                  </div>
                  <input
                    id="cfg-apibase"
                    type="text"
                    value={apiBase}
                    onChange={(e) => setApiBase(e.target.value)}
                    placeholder="https://api.openai.com/v1"
                    className="w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 py-2 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                  />
                </div>

                <div>
                  <div className="mb-1.5 flex items-center justify-between gap-2">
                    <label htmlFor="cfg-apikey" className="text-xs font-medium">
                      API Key（留空保持已有密钥）
                    </label>
                    <Badge
                      tone={
                        (scope === "kb" ? kbQuery.data?.has_api_key : globalQuery.data?.has_api_key)
                          ? "repaired"
                          : "warning"
                      }
                      dot
                    >
                      {(scope === "kb" ? kbQuery.data?.has_api_key : globalQuery.data?.has_api_key)
                        ? "已加密存储"
                        : "未配置"}
                    </Badge>
                  </div>
                  <input
                    id="cfg-apikey"
                    type="password"
                    autoComplete="off"
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    placeholder={
                      (scope === "kb" ? kbQuery.data?.has_api_key : globalQuery.data?.has_api_key)
                        ? "•••••••• 服务端永不回传明文"
                        : "输入新 API Key"
                    }
                    className="w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 py-2 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                  />
                </div>

                <div>
                  <div className="mb-1.5 flex items-center justify-between gap-2">
                    <label htmlFor="cfg-lang" className="text-xs font-medium">
                      知识库编译语言
                    </label>
                    {renderInheritanceBadge(sources?.language)}
                  </div>
                  <input
                    id="cfg-lang"
                    type="text"
                    value={language}
                    onChange={(e) => setLanguage(e.target.value)}
                    className="w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 py-2 text-xs text-[var(--text-primary)]"
                  />
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-3 border-t border-[var(--border-subtle)] pt-4">
                <Button
                  variant="subtle"
                  size="sm"
                  loading={testingModel}
                  icon={<Play className="h-3.5 w-3.5" aria-hidden="true" />}
                  onClick={() => void handleTestModel()}
                >
                  测试模型连通性
                </Button>
                {probeStatus && (
                  <Badge tone={probeStatus.ok ? "repaired" : "error"} dot>
                    {probeStatus.text}
                  </Badge>
                )}
              </div>
            </Card>
          )}

          {/* 2. Validation Strictness Policy Large Card Selector */}
          {section === "validation" && (
            <Card padding="lg" className="space-y-5">
              <CardHeader
                title="导入校验严格度模式（ValidationPolicy）"
                subtitle="控制 LLM 编译产物遇到格式偏差、幽灵双链或单页截断时的容错与阻断策略"
                icon={
                  <ShieldAlert
                    className="h-4 w-4 text-[var(--status-repaired)]"
                    aria-hidden="true"
                  />
                }
                actions={renderInheritanceBadge(policyQuery.data?.source)}
              />

              <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2">
                <button
                  type="button"
                  onClick={() => {
                    setValidationMode("lenient");
                    setAllowPartial(true);
                  }}
                  aria-pressed={validationMode === "lenient"}
                  className={`flex cursor-pointer flex-col rounded-xl border-2 p-4 text-left transition-all ${
                    validationMode === "lenient"
                      ? "border-[var(--status-repaired)] bg-[var(--status-repaired-soft)]/55"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/30 hover:border-[var(--border-strong)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <ShieldCheck
                        className="h-4.5 w-4.5 text-[var(--status-repaired)]"
                        aria-hidden="true"
                      />
                      <span className="text-sm font-semibold text-[var(--text-primary)]">
                        宽松容错模式
                      </span>
                      <Badge tone="repaired">推荐</Badge>
                    </div>
                    {validationMode === "lenient" && (
                      <CheckCircle2
                        className="h-4.5 w-4.5 text-[var(--status-repaired)]"
                        aria-hidden="true"
                      />
                    )}
                  </div>
                  <p className="mt-2 text-xs leading-relaxed text-[var(--text-secondary)]">
                    自动修复 JSON/YAML 轻微偏差、降级未定义双链、单页失败转入待补衍生页，绝不中断整批文档导入。
                  </p>
                  <div className="mt-3 font-mono text-[10px] text-[var(--text-muted)]">
                    mode = &quot;lenient&quot;
                  </div>
                </button>

                <button
                  type="button"
                  onClick={() => {
                    setValidationMode("strict");
                    setAllowPartial(false);
                  }}
                  aria-pressed={validationMode === "strict"}
                  className={`flex cursor-pointer flex-col rounded-xl border-2 p-4 text-left transition-all ${
                    validationMode === "strict"
                      ? "border-[var(--status-warning)] bg-[var(--status-warning-soft)]/55"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/30 hover:border-[var(--border-strong)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <ShieldAlert
                        className="h-4.5 w-4.5 text-[var(--status-warning)]"
                        aria-hidden="true"
                      />
                      <span className="text-sm font-semibold text-[var(--text-primary)]">
                        严格审计模式
                      </span>
                      <Badge tone="warning">合规</Badge>
                    </div>
                    {validationMode === "strict" && (
                      <CheckCircle2
                        className="h-4.5 w-4.5 text-[var(--status-warning)]"
                        aria-hidden="true"
                      />
                    )}
                  </div>
                  <p className="mt-2 text-xs leading-relaxed text-[var(--text-secondary)]">
                    启用全量 Schema 门禁、严格双链白名单校验与完整发布断言，适用于高合规与出版审计场景。
                  </p>
                  <div className="mt-3 font-mono text-[10px] text-[var(--text-muted)]">
                    mode = &quot;strict&quot;
                  </div>
                </button>
              </div>

              <div className="space-y-3.5 border-t border-[var(--border-subtle)] pt-4 text-xs">
                <div className="flex items-center justify-between gap-4">
                  <div>
                    <div className="font-medium text-[var(--text-primary)]">
                      允许部分发布（PARTIAL_PUBLISHED）
                    </div>
                    <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                      个别概念/实体页生成失败时先发布摘要与成功页面，失败页记录至待补队列。
                    </div>
                  </div>
                  <Switch.Root
                    checked={allowPartial}
                    onCheckedChange={setAllowPartial}
                    aria-label="允许部分发布"
                    className="relative h-5.5 w-10 shrink-0 cursor-pointer rounded-full bg-[var(--border-strong)] transition-colors data-[state=checked]:bg-[var(--accent)]"
                  >
                    <Switch.Thumb className="block h-4.5 w-4.5 translate-x-0.5 rounded-full bg-white shadow-xs transition-transform data-[state=checked]:translate-x-5" />
                  </Switch.Root>
                </div>

                <div className="flex items-center justify-between gap-4">
                  <div>
                    <div className="font-medium text-[var(--text-primary)]">
                      启用多轮 LLM 双链消歧（高级）
                    </div>
                    <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                      默认关闭以节省 Token；开启后遇未定义双链会调用 LLM 在全目录中自动消歧。
                    </div>
                  </div>
                  <Switch.Root
                    checked={llmDisambig}
                    onCheckedChange={setLlmDisambig}
                    aria-label="启用多轮 LLM 双链消歧"
                    className="relative h-5.5 w-10 shrink-0 cursor-pointer rounded-full bg-[var(--border-strong)] transition-colors data-[state=checked]:bg-[var(--accent)]"
                  >
                    <Switch.Thumb className="block h-4.5 w-4.5 translate-x-0.5 rounded-full bg-white shadow-xs transition-transform data-[state=checked]:translate-x-5" />
                  </Switch.Root>
                </div>
              </div>
            </Card>
          )}

          {/* 3. Visual Parser Provider Card Grid */}
          {section === "parsers" && (
            <Card padding="lg" className="space-y-4">
              <CardHeader
                title="可插拔文档解析器 Provider"
                subtitle="按文档扩展名与优先级路由，远端服务不可用时自动无缝降级至内置轻量层"
                icon={<FileStack className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
                actions={
                  <Badge tone="accent">
                    当前首选：{parsersQuery.data?.active_provider || "builtin_light"}
                  </Badge>
                }
              />

              <div className="ukb-parser-grid">
                {parsers.map((p) => {
                  const isActive =
                    (parsersQuery.data?.active_provider || "builtin_light") === p.provider_id;
                  return (
                    <div
                      key={p.provider_id}
                      className={`flex flex-col justify-between gap-3 rounded-xl border p-4 text-xs transition-colors ${
                        isActive
                          ? "border-[var(--accent-border)] bg-[var(--accent-soft)]/35"
                          : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/35"
                      }`}
                    >
                      <div className="space-y-2">
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="font-semibold text-[var(--text-primary)]">
                              {p.capabilities.display_name || p.provider_id}
                            </div>
                            <div className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">
                              {p.provider_id}
                              {p.latency_ms != null ? ` · ${p.latency_ms} ms` : ""}
                            </div>
                          </div>
                          <Badge tone={parserHealthTone(p.health)} dot>
                            {p.health}
                          </Badge>
                        </div>

                        <div className="flex flex-wrap gap-1.5">
                          {p.capabilities.requires_network ? (
                            <Badge
                              tone="neutral"
                              icon={<Globe className="h-2.5 w-2.5" aria-hidden="true" />}
                            >
                              远端服务
                            </Badge>
                          ) : (
                            <Badge
                              tone="repaired"
                              icon={<HardDrive className="h-2.5 w-2.5" aria-hidden="true" />}
                            >
                              本地运行
                            </Badge>
                          )}
                          {p.capabilities.supports_ocr && <Badge tone="deferred">OCR</Badge>}
                          {p.capabilities.supports_layout_pdf && (
                            <Badge tone="accent">版面坐标</Badge>
                          )}
                        </div>

                        <p className="text-[11px] leading-relaxed text-[var(--text-muted)]">
                          支持：{p.capabilities.extensions.join(" ")} · {p.reason || "就绪"}
                        </p>
                      </div>

                      <div className="flex items-center gap-2 border-t border-[var(--border-subtle)] pt-3">
                        {p.capabilities.requires_network ? (
                          <input
                            type="text"
                            value={parserEndpoints[p.provider_id] ?? p.config?.endpoint ?? ""}
                            onChange={(e) =>
                              setParserEndpoints((prev) => ({
                                ...prev,
                                [p.provider_id]: e.target.value,
                              }))
                            }
                            placeholder="https://parser-endpoint/api"
                            aria-label={`${p.provider_id} 服务端点 URL`}
                            className="min-w-0 flex-1 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-surface)] px-2.5 py-1.5 font-mono text-[11px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                          />
                        ) : (
                          <span className="flex-1 text-[11px] text-[var(--text-muted)]">
                            无需端点配置
                          </span>
                        )}
                        <Button
                          variant="secondary"
                          size="xs"
                          loading={probingParserId === p.provider_id}
                          icon={<Radar className="h-3 w-3" aria-hidden="true" />}
                          onClick={() => void handleProbeParser(p.provider_id)}
                        >
                          探活
                        </Button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
};
