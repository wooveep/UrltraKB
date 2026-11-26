import React, { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Cpu, FileStack, Palette, Save, ShieldCheck } from "lucide-react";
import { apiClient } from "../api/client";
import { providersApi } from "../api/providersApi";
import type { ProviderUpsertPayload } from "../api/providerTypes";
import { pickFile, saveFile } from "../api/tauriBridge";
import type {
  AnswerReasoningEffort,
  AnswerStyle,
  CompileProfile,
  IndexReasoningEffort,
  OcrConfigValues,
  PaddleOcrTestResponse,
  ValidationMode,
  VisionConfigValues,
  VisionTestResponse,
} from "../api/types";
import { AnswerStyleSettingsCard } from "../components/settings/AnswerStyleSettingsCard";
import { ModelSettingsPanel } from "../components/settings/ModelSettingsPanel";
import {
  DEFAULT_PARSERS,
  PADDLE_OCR_DEFAULT_ENDPOINT,
  ParserSettingsPanel,
} from "../components/settings/ParserSettingsPanel";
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

const DEFAULT_OCR_CONFIG: OcrConfigValues = {
  mode: "off",
  backend: "local_light",
  endpoint: PADDLE_OCR_DEFAULT_ENDPOINT,
  model: "PaddleOCR-VL-1.6",
};

const DEFAULT_VISION_CONFIG: VisionConfigValues = {
  enabled: false,
  source: "reuse_main",
  model: "openai/gpt-4.1-mini",
  endpoint: null,
  verified_connection: null,
  max_calls: 16,
  max_output_tokens: 1024,
};

export const SettingsPage: React.FC = () => {
  const { activeKb, setPreferredValidationMode, setPreferredAnswerStyle, pushToast } =
    useAppStore();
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
  const [answerStyle, setAnswerStyle] = useState<AnswerStyle>("natural");
  const [answerTemperature, setAnswerTemperature] = useState<number | null>(null);
  const [answerReasoningEffort, setAnswerReasoningEffort] =
    useState<AnswerReasoningEffort>("default");

  // OCR & Vision recognition settings
  const [ocrConfig, setOcrConfig] = useState<OcrConfigValues>(DEFAULT_OCR_CONFIG);
  const [ocrHasKey, setOcrHasKey] = useState(false);
  const [ocrApiKeyDraft, setOcrApiKeyDraft] = useState("");
  const [clearOcrKey, setClearOcrKey] = useState(false);
  const [testingPaddleOcr, setTestingPaddleOcr] = useState(false);
  const [paddleTestResult, setPaddleTestResult] = useState<PaddleOcrTestResponse | null>(null);

  const [visionConfig, setVisionConfig] = useState<VisionConfigValues>(DEFAULT_VISION_CONFIG);
  const [visionHasKey, setVisionHasKey] = useState(false);
  const [visionApiKeyDraft, setVisionApiKeyDraft] = useState("");
  const [clearVisionKey, setClearVisionKey] = useState(false);
  const [testingVision, setTestingVision] = useState(false);
  const [visionTestResult, setVisionTestResult] = useState<VisionTestResponse | null>(null);

  const [saving, setSaving] = useState(false);
  const [probingParserId, setProbingParserId] = useState<string | null>(null);
  const [resettingProvider, setResettingProvider] = useState(false);
  const [installingLocalOcr, setInstallingLocalOcr] = useState(false);
  const [importingLocalOcr, setImportingLocalOcr] = useState(false);
  const [exportingLocalOcr, setExportingLocalOcr] = useState(false);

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

  const localOcrQuery = useQuery({
    queryKey: ["local-ocr-status"],
    queryFn: () => apiClient.getLocalOcrStatus(),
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
    setAnswerStyle(
      cfg.answer_style === "concise" || cfg.answer_style === "audit" ? cfg.answer_style : "natural",
    );
    setAnswerTemperature(
      typeof cfg.answer_temperature === "number" ? cfg.answer_temperature : null,
    );
    setAnswerReasoningEffort(
      cfg.answer_reasoning_effort === "none" ||
        cfg.answer_reasoning_effort === "low" ||
        cfg.answer_reasoning_effort === "medium" ||
        cfg.answer_reasoning_effort === "high"
        ? cfg.answer_reasoning_effort
        : "default",
    );

    if (cfg.ocr) {
      setOcrConfig({
        mode: cfg.ocr.mode === "auto" ? "auto" : "off",
        backend: cfg.ocr.backend === "cloud_full" ? "cloud_full" : "local_light",
        endpoint: cfg.ocr.endpoint || PADDLE_OCR_DEFAULT_ENDPOINT,
        model: cfg.ocr.model || "PaddleOCR-VL-1.6",
        profile: cfg.ocr.profile,
        discovered_attachments: cfg.ocr.discovered_attachments,
      });
    } else {
      setOcrConfig(DEFAULT_OCR_CONFIG);
    }
    setOcrHasKey(Boolean(cfg.ocr_has_key));
    setOcrApiKeyDraft("");
    setClearOcrKey(false);
    setPaddleTestResult(null);

    if (cfg.vision) {
      setVisionConfig({
        enabled: Boolean(cfg.vision.enabled),
        source: cfg.vision.source === "dedicated" ? "dedicated" : "reuse_main",
        model: cfg.vision.model || "openai/gpt-4.1-mini",
        endpoint: cfg.vision.endpoint ?? null,
        verified_connection: cfg.vision.verified_connection ?? null,
        max_calls: typeof cfg.vision.max_calls === "number" ? cfg.vision.max_calls : 16,
        max_output_tokens: cfg.vision.max_output_tokens ?? 1024,
      });
    } else {
      setVisionConfig(DEFAULT_VISION_CONFIG);
    }
    setVisionHasKey(Boolean(cfg.vision_has_key));
    setVisionApiKeyDraft("");
    setClearVisionKey(false);
    setVisionTestResult(null);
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
        const ocrPayload: Record<string, unknown> = {
          mode: ocrConfig.mode,
          backend: ocrConfig.backend,
          endpoint: (ocrConfig.endpoint || PADDLE_OCR_DEFAULT_ENDPOINT).trim(),
          model: (ocrConfig.model || "PaddleOCR-VL-1.6").trim(),
        };
        const visionPayload: Record<string, unknown> = {
          enabled: visionConfig.enabled,
          source: visionConfig.source,
          model: visionConfig.model.trim() || "openai/gpt-4.1-mini",
          endpoint:
            visionConfig.source === "dedicated" && visionConfig.endpoint?.trim()
              ? visionConfig.endpoint.trim()
              : null,
          verified_connection: visionConfig.verified_connection ?? null,
          max_calls: visionConfig.max_calls,
          max_output_tokens: visionConfig.max_output_tokens ?? 1024,
        };

        const patchBody: {
          config: Record<string, unknown>;
          ocr_api_key?: string | null;
          vision_api_key?: string | null;
        } = {
          config: { ocr: ocrPayload, vision: visionPayload },
        };

        if (clearOcrKey) {
          patchBody.ocr_api_key = null;
        } else if (ocrApiKeyDraft.trim()) {
          patchBody.ocr_api_key = ocrApiKeyDraft.trim();
        }

        if (clearVisionKey) {
          patchBody.vision_api_key = null;
        } else if (visionApiKeyDraft.trim()) {
          patchBody.vision_api_key = visionApiKeyDraft.trim();
        }

        if (scope === "kb" && activeKb) {
          await apiClient.patchKbConfig({ kb: activeKb, ...patchBody });
        } else {
          await apiClient.patchGlobalConfig(patchBody);
        }

        setOcrApiKeyDraft("");
        setClearOcrKey(false);
        setVisionApiKeyDraft("");
        setClearVisionKey(false);
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ["global-config"] }),
          queryClient.invalidateQueries({ queryKey: ["kb-config"] }),
          queryClient.invalidateQueries({ queryKey: ["parsers"] }),
        ]);
        pushToast({ title: "文档解析、OCR 与视觉设置已保存", tone: "success" });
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
        answer_style: answerStyle,
        answer_temperature: answerTemperature,
        answer_reasoning_effort:
          answerReasoningEffort === "default" ? null : answerReasoningEffort,
        model_policy: { concurrency: preset.concurrency },
      };
      if (scope === "kb" && activeKb) {
        await apiClient.patchKbConfig({ kb: activeKb, config: perfPatch });
      } else {
        await apiClient.patchGlobalConfig({ config: perfPatch });
      }
      setPreferredValidationMode(validationMode);
      setPreferredAnswerStyle(answerStyle);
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

  const handleResetToBuiltin = async () => {
    setResettingProvider(true);
    try {
      await apiClient.updateParserProviders({
        kb: scope === "kb" ? activeKb : undefined,
        parser_provider: "builtin_light",
      });
      await queryClient.invalidateQueries({ queryKey: ["parsers"] });
      pushToast({ title: "已切回内置轻量解析器默认配置", tone: "success" });
    } catch (err) {
      pushToast({
        title: "切换解析器失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setResettingProvider(false);
    }
  };

  const handleProbeParser = async (providerId: string) => {
    setProbingParserId(providerId);
    try {
      const res = await apiClient.probeParser(providerId, {
        kb: scope === "kb" ? activeKb : undefined,
      });
      pushToast({
        title: `本机解析器 ${providerId} 检测：${res.available ? "就绪" : res.health}`,
        description:
          res.reason || (res.latency_ms != null ? `响应耗时 ${res.latency_ms} ms` : undefined),
        tone: res.available ? "success" : "warning",
      });
      void parsersQuery.refetch();
    } catch (err) {
      pushToast({
        title: `检测 ${providerId} 失败`,
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setProbingParserId(null);
    }
  };

  const handleInstallLocalOcr = async () => {
    setInstallingLocalOcr(true);
    try {
      await apiClient.installLocalOcr();
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["local-ocr-status"] }),
        queryClient.invalidateQueries({ queryKey: ["parsers"] }),
      ]);
      pushToast({ title: "本地 RapidOCR 离线包安装完成并通过自检", tone: "success" });
    } catch (err) {
      pushToast({
        title: "在线安装本地 OCR 失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setInstallingLocalOcr(false);
    }
  };

  const handleImportLocalOcr = async (manualPath?: string) => {
    let selectedPath = manualPath;
    if (!selectedPath) {
      const picked = await pickFile({
        title: "选择本地 RapidOCR 离线包 (.zip)",
        filterName: "RapidOCR 离线包",
        extensions: ["zip"],
      });
      if (!picked) {
        pushToast({
          title: "未选择离线包",
          description: "若处于浏览器调试模式，可展开下方「手动指定离线包路径」填写 .zip 路径。",
          tone: "info",
        });
        return;
      }
      selectedPath = picked;
    }

    setImportingLocalOcr(true);
    try {
      await apiClient.importLocalOcrPackage(selectedPath);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["local-ocr-status"] }),
        queryClient.invalidateQueries({ queryKey: ["parsers"] }),
      ]);
      pushToast({ title: "已校验并导入本地 RapidOCR 离线包", tone: "success" });
    } catch (err) {
      pushToast({
        title: "导入本地 OCR 离线包失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setImportingLocalOcr(false);
    }
  };

  const handleExportLocalOcr = async (manualPath?: string) => {
    let destinationPath = manualPath;
    if (!destinationPath) {
      const picked = await saveFile({
        title: "导出本地 RapidOCR 离线包",
        defaultPath: "ultrakb-rapidocr-cpu-profile.zip",
        filterName: "RapidOCR 离线包",
        extensions: ["zip"],
      });
      if (!picked) {
        return;
      }
      destinationPath = picked;
    }

    setExportingLocalOcr(true);
    try {
      const res = await apiClient.exportLocalOcrPackage(destinationPath);
      pushToast({
        title: "本地 OCR 离线包导出成功",
        description: `${res.path}（SHA256: ${res.sha256.slice(0, 12)}…）`,
        tone: "success",
      });
    } catch (err) {
      pushToast({
        title: "导出本地 OCR 离线包失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setExportingLocalOcr(false);
    }
  };

  const handleTestPaddleOcr = async () => {
    setTestingPaddleOcr(true);
    setPaddleTestResult(null);
    try {
      const res = await apiClient.testPaddleOcrConnection({
        kb: scope === "kb" ? activeKb : undefined,
        endpoint: (ocrConfig.endpoint || PADDLE_OCR_DEFAULT_ENDPOINT).trim(),
        api_key: ocrApiKeyDraft.trim() || undefined,
        model: (ocrConfig.model || "PaddleOCR-VL-1.6").trim(),
      });
      setPaddleTestResult(res);
      pushToast({
        title: res.ok ? "飞桨 OCR 连接测试通过" : "飞桨 OCR 连接测试失败",
        description: res.message,
        tone: res.ok ? "success" : "warning",
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setPaddleTestResult({
        ok: false,
        endpoint: ocrConfig.endpoint || PADDLE_OCR_DEFAULT_ENDPOINT,
        model: ocrConfig.model || "PaddleOCR-VL-1.6",
        latency_ms: 0,
        message: msg,
      });
      pushToast({ title: "飞桨 OCR 测试失败", description: msg, tone: "error" });
    } finally {
      setTestingPaddleOcr(false);
    }
  };

  const handleTestVision = async () => {
    setTestingVision(true);
    setVisionTestResult(null);
    try {
      const res = await apiClient.testVisionConnection({
        kb: scope === "kb" ? activeKb : undefined,
        source: visionConfig.source,
        model: visionConfig.source === "dedicated" ? visionConfig.model.trim() : undefined,
        endpoint:
          visionConfig.source === "dedicated"
            ? visionConfig.endpoint?.trim() || undefined
            : undefined,
        api_key:
          visionConfig.source === "dedicated" ? visionApiKeyDraft.trim() || undefined : undefined,
      });
      setVisionTestResult(res);
      if (res.verified && res.verified_connection) {
        setVisionConfig((prev) => ({ ...prev, verified_connection: res.verified_connection }));
      }
      pushToast({
        title: res.verified ? "视觉能力实测通过（请点击右上角保存设置）" : "视觉能力实测未通过",
        description: res.message,
        tone: res.verified ? "success" : "warning",
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setVisionTestResult({
        verified: false,
        verified_connection: null,
        source: visionConfig.source,
        model: visionConfig.model,
        message: msg,
      });
      pushToast({ title: "视觉能力实测失败", description: msg, tone: "error" });
    } finally {
      setTestingVision(false);
    }
  };

  const parsers =
    parsersQuery.data?.providers && parsersQuery.data.providers.length > 0
      ? parsersQuery.data.providers
      : DEFAULT_PARSERS;

  const activeProviderRecord = providersQuery.data?.providers.find((p) => p.is_active);
  const activeModelEntry = activeProviderRecord?.models.find(
    (m) => m.id === activeProviderRecord.active_model,
  );
  const mainModelName =
    providersQuery.data?.effective_model ||
    (scope === "kb" ? kbQuery.data?.model : globalQuery.data?.model);
  const mainModelDeclaresImage = Boolean(activeModelEntry?.input_types?.includes("image"));

  const navItems: Array<{
    id: SettingsSection;
    label: string;
    desc: string;
    icon: React.ComponentType<{ className?: string }>;
  }> = [
    { id: "model", label: "模型", desc: "提供商 / 自定义 API / 模型目录", icon: Cpu },
    { id: "validation", label: "导入与容错", desc: "容错策略 / 问答风格 / 性能并发", icon: ShieldCheck },
    { id: "parsers", label: "文档解析器", desc: "本地解析 / 飞桨 OCR / 视觉理解", icon: FileStack },
    { id: "appearance", label: "知识库与外观", desc: "主题 / 存储修复 / 快捷键", icon: Palette },
  ];

  return (
    <div className="h-full overflow-y-auto px-6 py-6">
      <div className="mx-auto max-w-6xl space-y-6 pb-12">
        <header className="flex flex-wrap items-end justify-between gap-4 border-b border-[var(--border-divider)] pb-5">
          <div>
            <h1 className="text-[1.375rem] font-medium tracking-[-0.015em] text-[var(--text-primary)]">
              配置中心
            </h1>
            <p className="mt-1 text-sm font-normal text-[var(--text-muted)]">
              管理模型服务与自定义接口、导入容错策略、本地与飞桨文档解析及工作区外观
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
                <AnswerStyleSettingsCard
                  answerStyle={answerStyle}
                  onSelectAnswerStyle={setAnswerStyle}
                  answerTemperature={answerTemperature}
                  onSelectAnswerTemperature={setAnswerTemperature}
                  answerReasoningEffort={answerReasoningEffort}
                  onSelectAnswerReasoningEffort={setAnswerReasoningEffort}
                  sourceBadge={scope === "kb" ? kbQuery.data?.sources?.answer_style : undefined}
                />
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
                onProbeParser={(pid) => void handleProbeParser(pid)}
                onResetToBuiltin={() => void handleResetToBuiltin()}
                resettingProvider={resettingProvider}
                localOcrStatus={localOcrQuery.data ?? null}
                installingLocalOcr={installingLocalOcr}
                importingLocalOcr={importingLocalOcr}
                exportingLocalOcr={exportingLocalOcr}
                onInstallLocalOcr={() => void handleInstallLocalOcr()}
                onImportLocalOcr={(p) => void handleImportLocalOcr(p)}
                onExportLocalOcr={(p) => void handleExportLocalOcr(p)}
                ocrConfig={ocrConfig}
                ocrHasKey={ocrHasKey}
                ocrApiKeyDraft={ocrApiKeyDraft}
                clearOcrKey={clearOcrKey}
                onOcrConfigChange={(patch) => {
                  setOcrConfig((prev) => ({ ...prev, ...patch }));
                  setPaddleTestResult(null);
                }}
                onOcrApiKeyDraftChange={setOcrApiKeyDraft}
                onClearOcrKeyToggle={setClearOcrKey}
                testingPaddleOcr={testingPaddleOcr}
                paddleTestResult={paddleTestResult}
                onTestPaddleOcr={() => void handleTestPaddleOcr()}
                visionConfig={visionConfig}
                visionHasKey={visionHasKey}
                visionApiKeyDraft={visionApiKeyDraft}
                clearVisionKey={clearVisionKey}
                mainModelName={mainModelName}
                mainModelDeclaresImage={mainModelDeclaresImage}
                onVisionConfigChange={(patch) => {
                  setVisionConfig((prev) => ({ ...prev, ...patch }));
                  setVisionTestResult(null);
                }}
                onVisionApiKeyDraftChange={setVisionApiKeyDraft}
                onClearVisionKeyToggle={setClearVisionKey}
                testingVision={testingVision}
                visionTestResult={visionTestResult}
                onTestVision={() => void handleTestVision()}
              />
            )}

            {section === "appearance" && <WorkspaceAppearancePanel />}
          </div>
        </div>
      </div>
    </div>
  );
};
