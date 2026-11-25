import React, { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Cpu, FileStack, Palette, Save, ShieldCheck } from "lucide-react";
import { apiClient } from "../api/client";
import { providersApi } from "../api/providersApi";
import type { ProviderUpsertPayload } from "../api/providerTypes";
import type { CompileProfile, IndexReasoningEffort, ValidationMode } from "../api/types";
import { ModelSettingsPanel } from "../components/settings/ModelSettingsPanel";
import { DEFAULT_PARSERS, ParserSettingsPanel } from "../components/settings/ParserSettingsPanel";
import {
  CONCURRENCY_PRESETS,
  inferConcurrencyTier,
  PerformanceSettingsCard,
  type ConcurrencyTier,
} from "../components/settings/PerformanceSettingsCard";
import { ValidationSettingsPanel } from "../components/settings/ValidationSettingsPanel";
import { WorkspaceAppearancePanel } from "../components/settings/WorkspaceAppearancePanel";
import { Button, SegmentedControl } from "../components/ui";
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

  const [language, setLanguage] = useState("zh-CN");
  const [validationMode, setValidationMode] = useState<ValidationMode>("lenient");
  const [allowPartial, setAllowPartial] = useState(true);
  const [llmDisambig, setLlmDisambig] = useState(false);
  const [concurrencyTier, setConcurrencyTier] = useState<ConcurrencyTier>("standard");
  const [compileProfile, setCompileProfile] = useState<CompileProfile>("standard");
  const [indexModel, setIndexModel] = useState("");
  const [indexReasoningEffort, setIndexReasoningEffort] =
    useState<IndexReasoningEffort>("default");

  const [saving, setSaving] = useState(false);
  const [probingParserId, setProbingParserId] = useState<string | null>(null);
  const [activatingParserId, setActivatingParserId] = useState<string | null>(null);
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

  const providersQuery = useQuery({
    queryKey: ["model-providers", scope === "kb" ? activeKb : "global"],
    queryFn: () => providersApi.listProviders(scope === "kb" ? activeKb : undefined),
    retry: false,
  });

  const policyQuery = useQuery({
    queryKey: ["validation-policy", scope === "kb" ? activeKb : "global"],
    queryFn: () => apiClient.getValidationSettings(scope === "kb" ? activeKb : undefined),
    retry: false,
  });

  const parsersQuery = useQuery({
    queryKey: ["parsers", scope === "kb" ? activeKb : "global"],
    queryFn: () => apiClient.listParserProviders(scope === "kb" ? activeKb : undefined),
    retry: false,
  });

  useEffect(() => {
    const cfg = scope === "kb" ? kbQuery.data : globalQuery.data;
    if (!cfg) return;
    if (cfg.language) {
      setLanguage(cfg.language);
    }
    const effectiveConc = cfg.model_policy?.concurrency ?? cfg.compile_concurrency ?? 6;
    setConcurrencyTier(inferConcurrencyTier(effectiveConc));
    setCompileProfile(cfg.compile_profile === "fast" ? "fast" : "standard");
    setIndexModel(cfg.index_model ?? "");
    setIndexReasoningEffort(
      cfg.index_reasoning_effort === "low" || cfg.index_reasoning_effort === "none"
        ? cfg.index_reasoning_effort
        : "default",
    );
  }, [scope, kbQuery.data, globalQuery.data]);

  useEffect(() => {
    if (policyQuery.data) {
      setValidationMode(policyQuery.data.policy.mode);
      setAllowPartial(policyQuery.data.policy.allow_partial_publish);
      setLlmDisambig(policyQuery.data.policy.enable_llm_link_disambiguation);
    }
  }, [policyQuery.data]);

  const invalidateModelQueries = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["model-providers"] }),
      queryClient.invalidateQueries({ queryKey: ["global-config"] }),
      queryClient.invalidateQueries({ queryKey: ["kb-config"] }),
    ]);
  };

  const handleUpsertProvider = async (providerId: string, payload: ProviderUpsertPayload) => {
    await providersApi.upsertProvider(providerId, payload);
    await invalidateModelQueries();
    pushToast({
      title: `模型提供商 “${payload.display_name || providerId}” 已保存`,
      tone: "success",
    });
  };

  const handleDeleteProvider = async (providerId: string) => {
    await providersApi.deleteProvider(providerId);
    await invalidateModelQueries();
    pushToast({ title: "已删除模型提供商", tone: "info" });
  };

  const handleActivateProvider = async (providerId: string, modelId?: string) => {
    await providersApi.activateProvider(providerId, modelId);
    await invalidateModelQueries();
    pushToast({ title: "已切换默认模型", tone: "success" });
  };

  const handleLanguageChange = async (nextLang: string) => {
    setLanguage(nextLang);
    try {
      if (scope === "kb" && activeKb) {
        await apiClient.patchKbConfig({ kb: activeKb, config: { language: nextLang } });
      } else {
        await apiClient.patchGlobalConfig({ config: { language: nextLang } });
      }
      await invalidateModelQueries();
      pushToast({ title: `编译语言已切换为 ${nextLang}`, tone: "success" });
    } catch (err) {
      pushToast({
        title: "保存语言设置失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    }
  };

  const handleSaveValidationOrParserConfig = async () => {
    setSaving(true);
    try {
      if (section === "parsers") {
        const providersPayload: Record<string, Record<string, unknown>> = {};
        for (const [pid, endpoint] of Object.entries(parserEndpoints)) {
          if (endpoint.trim()) {
            providersPayload[pid] = { enabled: true, endpoint: endpoint.trim() };
          }
        }
        await apiClient.updateParserProviders({
          kb: scope === "kb" ? activeKb : undefined,
          parser_provider: parsersQuery.data?.active_provider || "builtin_light",
          providers: Object.keys(providersPayload).length > 0 ? providersPayload : undefined,
        });
        await queryClient.invalidateQueries({ queryKey: ["parsers"] });
        pushToast({ title: "解析器配置已保存", tone: "success" });
        return;
      }
      await apiClient.updateValidationSettings({
        kb: scope === "kb" ? activeKb : undefined,
        mode: validationMode,
        allow_partial_publish: allowPartial,
        enable_llm_link_disambiguation: llmDisambig,
      });
      const preset = CONCURRENCY_PRESETS[concurrencyTier];
      const perfPatch = {
        compile_profile: compileProfile,
        compile_concurrency: preset.concurrency,
        document_summary_concurrency: preset.summaryConcurrency,
        index_model: indexModel.trim() ? indexModel.trim() : null,
        index_reasoning_effort:
          indexReasoningEffort === "default" ? null : indexReasoningEffort,
        model_policy: { concurrency: preset.concurrency },
      };
      if (scope === "kb" && activeKb) {
        await apiClient.patchKbConfig({ kb: activeKb, config: perfPatch });
      } else {
        await apiClient.patchGlobalConfig({ config: perfPatch });
      }
      setPreferredValidationMode(validationMode);
      pushToast({ title: "配置已保存并立即生效", tone: "success" });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["validation-policy"] }),
        queryClient.invalidateQueries({ queryKey: ["global-config"] }),
        queryClient.invalidateQueries({ queryKey: ["kb-config"] }),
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

  const handleSelectActiveParser = async (providerId: string) => {
    setActivatingParserId(providerId);
    try {
      const endpoint = parserEndpoints[providerId]?.trim();
      await apiClient.updateParserProviders({
        kb: scope === "kb" ? activeKb : undefined,
        parser_provider: providerId,
        providers: endpoint ? { [providerId]: { enabled: true, endpoint } } : undefined,
      });
      await queryClient.invalidateQueries({ queryKey: ["parsers"] });
      pushToast({ title: `已将「${providerId}」设为首选解析器`, tone: "success" });
    } catch (err) {
      pushToast({
        title: "切换首选解析器失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setActivatingParserId(null);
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

  const navItems: Array<{
    id: SettingsSection;
    label: string;
    desc: string;
    icon: React.ComponentType<{ className?: string }>;
  }> = [
    { id: "model", label: "模型", desc: "提供商 / 自定义 API / 模型目录", icon: Cpu },
    { id: "validation", label: "导入与容错", desc: "智能容错 vs 严格审计", icon: ShieldCheck },
    { id: "parsers", label: "文档解析器", desc: "内置轻量 / MinerU / OCR", icon: FileStack },
    { id: "appearance", label: "知识库与外观", desc: "主题 / 存储修复 / 快捷键", icon: Palette },
  ];

  return (
    <div className="h-full overflow-y-auto px-6 py-6">
      <div className="mx-auto max-w-6xl space-y-6 pb-12">
        {/* Serene Minimal Header + Sliding Scope SegmentedControl */}
        <header className="flex flex-wrap items-end justify-between gap-4 border-b border-[var(--border-divider)] pb-5">
          <div>
            <h1 className="text-[1.375rem] font-medium tracking-[-0.015em] text-[var(--text-primary)]">
              配置中心
            </h1>
            <p className="mt-1 text-sm font-normal text-[var(--text-muted)]">
              管理模型服务与自定义接口、导入容错策略、可插拔文档解析器与工作区外观
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <SegmentedControl<"global" | "kb">
              label="配置作用域"
              value={scope}
              options={[
                { value: "global", label: "全局默认" },
                {
                  value: "kb",
                  label: `当前库 (${activeKb || "未选"})`,
                  disabled: !activeKb,
                },
              ]}
              onChange={setScope}
            />

            {(section === "validation" || section === "parsers") && (
              <Button
                variant="primary"
                size="sm"
                loading={saving}
                icon={<Save className="h-4 w-4" aria-hidden="true" />}
                onClick={() => void handleSaveValidationOrParserConfig()}
              >
                保存设置
              </Button>
            )}
          </div>
        </header>

        {/* Clean DeepSeek-Harness Split-Pane Settings Layout */}
        <div className="grid grid-cols-1 gap-7 lg:grid-cols-12">
          <nav aria-label="配置中心分类" className="space-y-1 lg:col-span-3">
            {navItems.map(({ id, label, desc, icon: Icon }) => {
              const active = section === id;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => setSection(id)}
                  aria-current={active ? "true" : undefined}
                  className={`ukb-interactive flex w-full cursor-pointer items-center gap-3 rounded-[14px] px-3 py-2.5 text-left ${
                    active
                      ? "bg-[var(--bg-active)] text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <span
                    className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px] ${
                      active
                        ? "bg-[var(--bg-surface)] text-[var(--accent)] shadow-[var(--shadow-xs)]"
                        : "bg-transparent text-[var(--text-muted)]"
                    }`}
                  >
                    <Icon className="h-4 w-4" aria-hidden="true" />
                  </span>
                  <div className="min-w-0">
                    <div className="text-sm font-medium">{label}</div>
                    <div className="mt-0.5 truncate text-xs font-normal text-[var(--text-muted)]">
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
                activeKb={scope === "kb" ? activeKb : undefined}
                providers={providersQuery.data?.providers ?? []}
                catalog={providersQuery.data?.catalog ?? []}
                language={language}
                onLanguageChange={(next) => void handleLanguageChange(next)}
                onUpsertProvider={handleUpsertProvider}
                onDeleteProvider={handleDeleteProvider}
                onActivateProvider={handleActivateProvider}
              />
            )}

            {section === "validation" && (
              <div className="space-y-5">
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
                <PerformanceSettingsCard
                  concurrencyTier={concurrencyTier}
                  onSelectConcurrencyTier={setConcurrencyTier}
                  compileProfile={compileProfile}
                  onSelectCompileProfile={setCompileProfile}
                  indexModel={indexModel}
                  onSelectIndexModel={setIndexModel}
                  indexReasoningEffort={indexReasoningEffort}
                  onSelectIndexReasoningEffort={setIndexReasoningEffort}
                  providers={providersQuery.data?.providers ?? []}
                  sourceBadge={
                    scope === "kb" ? kbQuery.data?.sources?.compile_concurrency : undefined
                  }
                />
              </div>
            )}

            {section === "parsers" && (
              <ParserSettingsPanel
                parsers={parsers}
                activeProvider={parsersQuery.data?.active_provider || "builtin_light"}
                probingParserId={probingParserId}
                activatingParserId={activatingParserId}
                parserEndpoints={parserEndpoints}
                onEndpointChange={(pid, url) =>
                  setParserEndpoints((prev) => ({ ...prev, [pid]: url }))
                }
                onProbeParser={(pid) => void handleProbeParser(pid)}
                onSelectActiveProvider={(pid) => void handleSelectActiveParser(pid)}
              />
            )}

            {section === "appearance" && <WorkspaceAppearancePanel />}
          </div>
        </div>
      </div>
    </div>
  );
};
