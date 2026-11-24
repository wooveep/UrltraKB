import React, { useEffect, useState } from "react";
import * as Switch from "@radix-ui/react-switch";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, Cpu, FileStack, Play, Save, ShieldAlert } from "lucide-react";
import { apiClient } from "../api/client";
import type { ParserProviderStatus, ValidationMode } from "../api/types";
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

export const SettingsPage: React.FC = () => {
  const { activeKb } = useAppStore();
  const [scope, setScope] = useState<"global" | "kb">(activeKb ? "kb" : "global");
  const [model, setModel] = useState("");
  const [apiBase, setApiBase] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [language, setLanguage] = useState("zh-CN");
  const [validationMode, setValidationMode] = useState<ValidationMode>("lenient");
  const [allowPartial, setAllowPartial] = useState(true);
  const [llmDisambig, setLlmDisambig] = useState(false);

  const [probeMessage, setProbeMessage] = useState<string | null>(null);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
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
    setSaveMessage(null);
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
      setSaveMessage("配置与校验严格度策略已保存。");
      void globalQuery.refetch();
      void kbQuery.refetch();
      void policyQuery.refetch();
    } catch (err) {
      setSaveMessage(err instanceof Error ? err.message : "保存配置失败");
    }
  };

  const handleTestModel = async () => {
    setProbeMessage("正在测试模型连通性...");
    try {
      const res = await apiClient.testModelConnection({
        kb: scope === "kb" ? activeKb : undefined,
      });
      setProbeMessage(`${res.state === "passed" ? "连通成功" : "连通失败"}：${res.message}`);
    } catch (err) {
      setProbeMessage(err instanceof Error ? err.message : "模型连通测试失败");
    }
  };

  const handleProbeParser = async (providerId: string) => {
    setProbingParserId(providerId);
    try {
      const res = await apiClient.probeParser(providerId, {
        kb: scope === "kb" ? activeKb : undefined,
        endpoint: parserEndpoints[providerId] || undefined,
      });
      setSaveMessage(
        `解析器 ${providerId} 探活结果：${res.health}${res.reason ? ` (${res.reason})` : ""}`,
      );
      void parsersQuery.refetch();
    } catch (err) {
      setSaveMessage(err instanceof Error ? err.message : `探活 ${providerId} 失败`);
    } finally {
      setProbingParserId(null);
    }
  };

  const parsers =
    parsersQuery.data?.providers && parsersQuery.data.providers.length > 0
      ? parsersQuery.data.providers
      : DEFAULT_PARSERS;

  return (
    <div className="mx-auto max-w-5xl space-y-5 pb-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight">设置中心</h1>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            管理全局默认 / 本库覆盖模型配置、导入校验严格度与可插拔文档解析器 Provider。
          </p>
        </div>

        <div className="inline-flex rounded-xl border border-slate-200 bg-slate-100 p-1 text-xs dark:border-slate-800 dark:bg-slate-900">
          <button
            type="button"
            onClick={() => setScope("global")}
            className={`rounded-lg px-3 py-1.5 font-medium ${
              scope === "global"
                ? "bg-white text-slate-900 shadow-2xs dark:bg-slate-800 dark:text-white"
                : "text-slate-500"
            }`}
          >
            全局默认
          </button>
          <button
            type="button"
            disabled={!activeKb}
            onClick={() => setScope("kb")}
            className={`rounded-lg px-3 py-1.5 font-medium disabled:opacity-40 ${
              scope === "kb"
                ? "bg-white text-slate-900 shadow-2xs dark:bg-slate-800 dark:text-white"
                : "text-slate-500"
            }`}
          >
            本库覆盖 ({activeKb || "未选"})
          </button>
        </div>
      </div>

      {saveMessage && (
        <div className="rounded-lg border border-sky-500/30 bg-sky-500/10 px-3.5 py-2 text-xs text-sky-700 dark:text-sky-300">
          {saveMessage}
        </div>
      )}

      {/* 1. Model Connection & Presets */}
      <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900/70">
        <div className="flex items-center justify-between">
          <h2 className="flex items-center gap-2 text-sm font-semibold">
            <Cpu className="h-4 w-4 text-sky-500" />
            模型连接与预设模板
          </h2>
          {scope === "kb" && kbQuery.data?.sources?.model && (
            <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-500 dark:bg-slate-800">
              来源：{kbQuery.data.sources.model === "kb" ? "本库覆盖" : "继承全局"}
            </span>
          )}
        </div>

        {(templatesQuery.data?.templates ?? []).length > 0 && (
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
                className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs hover:border-sky-400 dark:border-slate-700 dark:bg-slate-800"
              >
                {tpl.name}
              </button>
            ))}
          </div>
        )}

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div>
            <label className="mb-1 block text-xs font-medium">模型名称 (LiteLLM)</label>
            <input
              type="text"
              value={model}
              onChange={(e) => setModel(e.target.value)}
              placeholder="openai/gpt-4.1-mini 或 deepseek/deepseek-chat"
              className="w-full rounded-lg border border-slate-300 bg-transparent px-3 py-2 font-mono text-xs outline-none focus:border-sky-500 dark:border-slate-700"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium">自定义 API Base URL（可选）</label>
            <input
              type="text"
              value={apiBase}
              onChange={(e) => setApiBase(e.target.value)}
              placeholder="https://api.openai.com/v1"
              className="w-full rounded-lg border border-slate-300 bg-transparent px-3 py-2 font-mono text-xs outline-none focus:border-sky-500 dark:border-slate-700"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium">
              API Key（留空保持已有密钥，服务端永不回传明文）
            </label>
            <input
              type="password"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder={
                (scope === "kb" ? kbQuery.data?.has_api_key : globalQuery.data?.has_api_key)
                  ? "•••••••• 已配置"
                  : "输入新 API Key"
              }
              className="w-full rounded-lg border border-slate-300 bg-transparent px-3 py-2 font-mono text-xs outline-none focus:border-sky-500 dark:border-slate-700"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium">知识库编译语言</label>
            <input
              type="text"
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              className="w-full rounded-lg border border-slate-300 bg-transparent px-3 py-2 text-xs outline-none focus:border-sky-500 dark:border-slate-700"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={() => void handleTestModel()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/10 px-3 py-1.5 text-xs font-medium text-sky-700 hover:bg-sky-500/20 dark:text-sky-300"
          >
            <Play className="h-3.5 w-3.5" />
            测试模型连通性
          </button>
          {probeMessage && <span className="text-xs text-slate-500">{probeMessage}</span>}
        </div>
      </section>

      {/* 2. Validation Strictness Policy (lenient vs strict) */}
      <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900/70">
        <div className="flex items-center gap-2">
          <ShieldAlert className="h-4 w-4 text-emerald-500" />
          <h2 className="text-sm font-semibold">导入校验严格度模式（ValidationPolicy）</h2>
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <button
            type="button"
            onClick={() => {
              setValidationMode("lenient");
              setAllowPartial(true);
            }}
            className={`rounded-xl border p-3.5 text-left transition ${
              validationMode === "lenient"
                ? "border-emerald-500 bg-emerald-500/10"
                : "border-slate-200 hover:border-slate-300 dark:border-slate-800"
            }`}
          >
            <div className="flex items-center justify-between text-xs font-semibold">
              <span>宽松容错模式 (lenient · 默认)</span>
              {validationMode === "lenient" && (
                <CheckCircle2 className="h-4 w-4 text-emerald-500" />
              )}
            </div>
            <p className="mt-1 text-[11px] leading-relaxed text-slate-500 dark:text-slate-400">
              自动修复 JSON/YAML 轻微偏差、剥离未定义双链、单页失败转入待补衍生页，绝不中断整批导入。
            </p>
          </button>

          <button
            type="button"
            onClick={() => {
              setValidationMode("strict");
              setAllowPartial(false);
            }}
            className={`rounded-xl border p-3.5 text-left transition ${
              validationMode === "strict"
                ? "border-amber-500 bg-amber-500/10"
                : "border-slate-200 hover:border-slate-300 dark:border-slate-800"
            }`}
          >
            <div className="flex items-center justify-between text-xs font-semibold">
              <span>严格审计模式 (strict)</span>
              {validationMode === "strict" && <CheckCircle2 className="h-4 w-4 text-amber-500" />}
            </div>
            <p className="mt-1 text-[11px] leading-relaxed text-slate-500 dark:text-slate-400">
              开启全量 Schema 门禁、双链白名单校验与完整发布断言，适用于高合规审计场景。
            </p>
          </button>
        </div>

        <div className="space-y-3 border-t border-slate-200 pt-3 text-xs dark:border-slate-800">
          <div className="flex items-center justify-between">
            <div>
              <div className="font-medium">允许部分发布（PARTIAL_PUBLISHED）</div>
              <div className="text-[11px] text-slate-500">
                个别概念/实体页生成失败时先发布摘要与成功页，失败页记录至待补队列。
              </div>
            </div>
            <Switch.Root
              checked={allowPartial}
              onCheckedChange={setAllowPartial}
              className="relative h-5 w-9 rounded-full bg-slate-300 transition data-[state=checked]:bg-sky-600 dark:bg-slate-700"
            >
              <Switch.Thumb className="block h-4 w-4 translate-x-0.5 rounded-full bg-white transition data-[state=checked]:translate-x-4" />
            </Switch.Root>
          </div>

          <div className="flex items-center justify-between">
            <div>
              <div className="font-medium">启用多轮 LLM 双链消歧（高级）</div>
              <div className="text-[11px] text-slate-500">
                默认关闭以节省 Token；开启后遇未定义双链会调用 LLM 在全目录中消歧。
              </div>
            </div>
            <Switch.Root
              checked={llmDisambig}
              onCheckedChange={setLlmDisambig}
              className="relative h-5 w-9 rounded-full bg-slate-300 transition data-[state=checked]:bg-sky-600 dark:bg-slate-700"
            >
              <Switch.Thumb className="block h-4 w-4 translate-x-0.5 rounded-full bg-white transition data-[state=checked]:translate-x-4" />
            </Switch.Root>
          </div>
        </div>
      </section>

      {/* 3. Pluggable Document Parser Providers */}
      <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900/70">
        <div className="flex items-center gap-2">
          <FileStack className="h-4 w-4 text-indigo-500" />
          <h2 className="text-sm font-semibold">可插拔文档解析器 Provider 配置与探活</h2>
        </div>

        <div className="space-y-2.5">
          {parsers.map((p) => (
            <div
              key={p.provider_id}
              className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 text-xs dark:border-slate-800 dark:bg-slate-950/40"
            >
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold">
                    {p.capabilities.display_name || p.provider_id}
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                      p.health === "available"
                        ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                        : p.health === "degraded"
                          ? "bg-amber-500/15 text-amber-600 dark:text-amber-400"
                          : "bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-400"
                    }`}
                  >
                    {p.health}
                  </span>
                  {p.capabilities.supports_ocr && (
                    <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] text-sky-600 dark:text-sky-300">
                      OCR
                    </span>
                  )}
                  {p.capabilities.supports_layout_pdf && (
                    <span className="rounded bg-indigo-500/15 px-1.5 py-0.5 text-[10px] text-indigo-600 dark:text-indigo-300">
                      版面坐标
                    </span>
                  )}
                </div>
                <div className="text-[11px] text-slate-500">
                  支持：{p.capabilities.extensions.join(", ")} · {p.reason || "就绪"}
                </div>
              </div>

              <div className="flex items-center gap-2">
                {p.capabilities.requires_network && (
                  <input
                    type="text"
                    value={parserEndpoints[p.provider_id] ?? ""}
                    onChange={(e) =>
                      setParserEndpoints((prev) => ({ ...prev, [p.provider_id]: e.target.value }))
                    }
                    placeholder="服务端点 URL"
                    className="w-48 rounded-lg border border-slate-300 bg-white px-2.5 py-1 font-mono text-[11px] outline-none focus:border-sky-500 dark:border-slate-700 dark:bg-slate-900"
                  />
                )}
                <button
                  type="button"
                  disabled={probingParserId === p.provider_id}
                  onClick={() => void handleProbeParser(p.provider_id)}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800"
                >
                  {probingParserId === p.provider_id ? "探活中..." : "探活"}
                </button>
              </div>
            </div>
          ))}
        </div>
      </section>

      <div className="flex justify-end">
        <button
          type="button"
          onClick={() => void handleSaveConfig()}
          className="inline-flex items-center gap-1.5 rounded-xl bg-sky-600 px-5 py-2.5 text-xs font-semibold text-white shadow-xs hover:bg-sky-500"
        >
          <Save className="h-4 w-4" />
          保存全部设置
        </button>
      </div>
    </div>
  );
};
