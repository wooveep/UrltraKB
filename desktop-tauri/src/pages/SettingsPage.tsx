import React, { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Cpu, FileStack, Palette, Save, ShieldCheck } from "lucide-react";
import { apiClient } from "../api/client";
import type { ValidationMode } from "../api/types";
import { ModelSettingsPanel } from "../components/settings/ModelSettingsPanel";
import { DEFAULT_PARSERS, ParserSettingsPanel } from "../components/settings/ParserSettingsPanel";
import { ValidationSettingsPanel } from "../components/settings/ValidationSettingsPanel";
import { WorkspaceAppearancePanel } from "../components/settings/WorkspaceAppearancePanel";
import { Button } from "../components/ui";
import { useAppStore } from "../store/useAppStore";

type SettingsSection = "model" | "validation" | "parsers" | "appearance";

export const SettingsPage: React.FC = () => {
  const { activeKb, setPreferredValidationMode, pushToast } = useAppStore();
  const queryClient = useQueryClient();
  const [section, setSection] = useState<SettingsSection>("model");
  const [scope, setScope] = useState<"global" | "kb">(activeKb ? "kb" : "global");

  useEffect(() => {
    if (scope === "kb" && !activeKb) {
      setScope("global");
    }
  }, [activeKb, scope]);
  const [model, setModel] = useState("");
  const [apiBase, setApiBase] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [language, setLanguage] = useState("zh-CN");
  const [validationMode, setValidationMode] = useState<ValidationMode>("lenient");
  const [allowPartial, setAllowPartial] = useState(true);
  const [llmDisambig, setLlmDisambig] = useState(false);

  const [testingModel, setTestingModel] = useState(false);
  const [saving, setSaving] = useState(false);
  const [probeStatus, setProbeStatus] = useState<{
    ok: boolean;
    text: string;
    latencyMs?: number;
  } | null>(null);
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
      const trimmedModel = model.trim();
      const trimmedApiBase = apiBase.trim();
      const trimmedApiKey = apiKey.trim();
      const configPatch: Record<string, unknown> = { language };
      if (trimmedModel) {
        configPatch.model = trimmedModel;
      }

      if (scope === "kb" && activeKb) {
        await apiClient.patchKbConfig({
          kb: activeKb,
          config: configPatch,
          openai_api_base: trimmedApiBase || null,
          ...(trimmedApiKey ? { api_key: trimmedApiKey } : {}),
        });
      } else {
        await apiClient.patchGlobalConfig({
          config: configPatch,
          openai_api_base: trimmedApiBase || null,
          ...(trimmedApiKey ? { api_key: trimmedApiKey } : {}),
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

      setPreferredValidationMode(validationMode);
      setApiKey("");
      pushToast({ title: "配置已保存并立即生效", tone: "success" });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["global-config"] }),
        queryClient.invalidateQueries({ queryKey: ["kb-config"] }),
        queryClient.invalidateQueries({ queryKey: ["validation-policy"] }),
      ]);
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
    const started = performance.now();
    try {
      const res = await apiClient.testModelConnection({
        kb: scope === "kb" ? activeKb : undefined,
        model: model.trim() || undefined,
        api_key: apiKey.trim() || undefined,
        api_base: apiBase.trim() || undefined,
      });
      const latencyMs = Math.max(1, Math.round(performance.now() - started));
      setProbeStatus({
        ok: res.state === "passed",
        text: `${res.state === "passed" ? "连接畅通" : "连接异常"}：${res.message}`,
        latencyMs,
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
        description:
          res.reason || (res.latency_ms != null ? `响应延迟 ${res.latency_ms} ms` : undefined),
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

  const hasApiKey = Boolean(
    scope === "kb" ? kbQuery.data?.has_api_key : globalQuery.data?.has_api_key,
  );

  const navItems: Array<{
    id: SettingsSection;
    label: string;
    desc: string;
    icon: React.ComponentType<{ className?: string }>;
  }> = [
    { id: "model", label: "模型与连接", desc: "供应商模板 / API Key", icon: Cpu },
    { id: "validation", label: "导入与容错", desc: "智能容错 vs 严格审计", icon: ShieldCheck },
    { id: "parsers", label: "文档解析器", desc: "内置轻量 / MinerU / OCR", icon: FileStack },
    { id: "appearance", label: "知识库与外观", desc: "主题 / 存储修复 / 快捷键", icon: Palette },
  ];

  return (
    <div className="h-full overflow-y-auto px-6 py-6">
      <div className="mx-auto max-w-6xl space-y-6 pb-10">
        {/* Clean Modern Header + Global/KB Scope Pill */}
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-[1.375rem] font-semibold tracking-[-0.015em] text-[var(--text-primary)]">
              配置中心
            </h1>
            <p className="mt-1 text-sm font-normal text-[var(--text-muted)]">
              清晰管理模型接入、导入容错策略、可插拔文档解析器与工作区外观体验
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <div
              role="group"
              aria-label="配置作用域"
              className="ukb-frosted inline-flex rounded-full p-1 text-sm"
            >
              <button
                type="button"
                onClick={() => setScope("global")}
                aria-pressed={scope === "global"}
                className={`cursor-pointer rounded-full px-4 py-1 font-medium transition-colors ${
                  scope === "global"
                    ? "bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                }`}
              >
                全局默认
              </button>
              <button
                type="button"
                disabled={!activeKb}
                onClick={() => setScope("kb")}
                aria-pressed={scope === "kb"}
                className={`cursor-pointer rounded-full px-4 py-1 font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
                  scope === "kb"
                    ? "bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                }`}
              >
                当前库 ({activeKb || "未选"})
              </button>
            </div>

            {section !== "appearance" && (
              <Button
                variant="primary"
                size="sm"
                loading={saving}
                icon={<Save className="h-4 w-4" aria-hidden="true" />}
                onClick={() => void handleSaveConfig()}
              >
                保存设置
              </Button>
            )}
          </div>
        </header>

        {/* Clean Split-Pane Settings Layout */}
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          <nav aria-label="配置中心分类" className="space-y-1.5 lg:col-span-3">
            {navItems.map(({ id, label, desc, icon: Icon }) => {
              const active = section === id;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => setSection(id)}
                  aria-current={active ? "true" : undefined}
                  className={`ukb-interactive flex w-full cursor-pointer items-center gap-3 rounded-2xl border px-3.5 py-3 text-left ${
                    active
                      ? "border-[var(--border-subtle)] bg-[var(--bg-frosted)] text-[var(--text-primary)] shadow-[var(--shadow-card)] backdrop-blur-md"
                      : "border-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <span
                    className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${
                      active
                        ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                        : "bg-[var(--bg-elevated)] text-[var(--text-muted)]"
                    }`}
                  >
                    <Icon className="h-4 w-4" aria-hidden="true" />
                  </span>
                  <div className="min-w-0">
                    <div className="text-sm font-medium">{label}</div>
                    <div className="mt-0.5 truncate text-[0.8125rem] font-normal text-[var(--text-muted)]">
                      {desc}
                    </div>
                  </div>
                </button>
              );
            })}
          </nav>

          <div className="lg:col-span-9">
            {section === "model" && (
              <ModelSettingsPanel
                scope={scope}
                model={model}
                onModelChange={setModel}
                apiBase={apiBase}
                onApiBaseChange={setApiBase}
                apiKey={apiKey}
                onApiKeyChange={setApiKey}
                language={language}
                onLanguageChange={setLanguage}
                hasApiKey={hasApiKey}
                sources={scope === "kb" ? kbQuery.data?.sources : undefined}
                templates={templatesQuery.data?.templates ?? []}
                testingModel={testingModel}
                probeStatus={probeStatus}
                onTestModel={() => void handleTestModel()}
              />
            )}

            {section === "validation" && (
              <ValidationSettingsPanel
                validationMode={validationMode}
                onSelectMode={(mode) => {
                  setValidationMode(mode);
                  setAllowPartial(mode === "lenient");
                }}
                allowPartial={allowPartial}
                onAllowPartialChange={setAllowPartial}
                llmDisambig={llmDisambig}
                onLlmDisambigChange={setLlmDisambig}
                policySource={policyQuery.data?.source}
              />
            )}

            {section === "parsers" && (
              <ParserSettingsPanel
                parsers={parsers}
                activeProvider={parsersQuery.data?.active_provider || "builtin_light"}
                probingParserId={probingParserId}
                parserEndpoints={parserEndpoints}
                onEndpointChange={(pid, url) =>
                  setParserEndpoints((prev) => ({ ...prev, [pid]: url }))
                }
                onProbeParser={(pid) => void handleProbeParser(pid)}
              />
            )}

            {section === "appearance" && <WorkspaceAppearancePanel />}
          </div>
        </div>
      </div>
    </div>
  );
};
