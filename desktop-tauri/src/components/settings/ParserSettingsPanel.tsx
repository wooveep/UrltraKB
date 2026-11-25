import React from "react";
import { Check, ChevronDown, FileStack, Globe, HardDrive, Radar } from "lucide-react";
import type { ParserProviderStatus } from "../../api/types";
import { Badge, Button, Card, CardHeader, type BadgeTone } from "../ui";

export const DEFAULT_PARSERS: ParserProviderStatus[] = [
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
      extensions: [".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx"],
      supports_layout_pdf: true,
      supports_ocr: false,
      requires_network: false,
      priority: 50,
    },
    available: false,
    health: "disabled",
    reason: "自动探测本机安装，失败自动降级内置轻量层",
  },
  {
    provider_id: "docling_local",
    capabilities: {
      provider_id: "docling_local",
      display_name: "本地 Docling（MIT/Apache-2.0 高精度多格式）",
      extensions: [".pdf", ".docx", ".pptx", ".xlsx", ".html", ".md", ".png", ".jpg"],
      supports_layout_pdf: true,
      supports_ocr: true,
      requires_network: false,
      priority: 70,
    },
    available: false,
    health: "unavailable",
    reason: "纯 CPU 可跑；执行 pip install docling 即可启用",
  },
  {
    provider_id: "rapidocr_local",
    capabilities: {
      provider_id: "rapidocr_local",
      display_name: "本地 RapidOCR（ONNX 离线中文 OCR）",
      extensions: [".pdf", ".png", ".jpg", ".webp", ".tiff"],
      supports_layout_pdf: false,
      supports_ocr: true,
      requires_network: false,
      priority: 55,
    },
    available: false,
    health: "unavailable",
    reason: "复用 ONNX Runtime；执行 pip install rapidocr-onnxruntime 启用",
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

function parserHealthTone(health: ParserProviderStatus["health"]): BadgeTone {
  if (health === "available") return "repaired";
  if (health === "degraded") return "warning";
  if (health === "unavailable") return "error";
  return "neutral";
}

export interface ParserSettingsPanelProps {
  parsers: ParserProviderStatus[];
  activeProvider: string;
  probingParserId: string | null;
  activatingParserId?: string | null;
  parserEndpoints: Record<string, string>;
  onEndpointChange: (providerId: string, url: string) => void;
  onProbeParser: (providerId: string) => void;
  onSelectActiveProvider?: (providerId: string) => void;
}

export const ParserSettingsPanel: React.FC<ParserSettingsPanelProps> = ({
  parsers,
  activeProvider,
  probingParserId,
  activatingParserId = null,
  parserEndpoints,
  onEndpointChange,
  onProbeParser,
  onSelectActiveProvider,
}) => {
  return (
    <Card padding="lg" className="space-y-4">
      <CardHeader
        title="可插拔文档解析器 Provider"
        subtitle="按扩展名与优先级智能路由，远端服务不可用时自动无缝降级至内置轻量层"
        icon={<FileStack className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
        actions={<Badge tone="accent">首选：{activeProvider}</Badge>}
      />

      <div className="ukb-parser-grid">
        {parsers.map((p) => {
          const isActive = activeProvider === p.provider_id;
          return (
            <div
              key={p.provider_id}
              className={`ukb-surface-transition flex flex-col justify-between gap-3.5 rounded-2xl border p-4.5 text-sm ${
                isActive
                  ? "border-[var(--accent-border)] bg-[var(--bg-surface)] shadow-[var(--shadow-card)] ring-2 ring-[var(--accent-soft)]"
                  : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/40"
              }`}
            >
              <div className="space-y-2.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="text-sm font-semibold text-[var(--text-primary)]">
                      {p.capabilities.display_name || p.provider_id}
                    </div>
                    <div className="mt-0.5 font-mono text-xs text-[var(--text-muted)]">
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
                      icon={<Globe className="h-3 w-3" aria-hidden="true" />}
                    >
                      远端服务
                    </Badge>
                  ) : (
                    <Badge
                      tone="repaired"
                      icon={<HardDrive className="h-3 w-3" aria-hidden="true" />}
                    >
                      本机运行
                    </Badge>
                  )}
                  {p.capabilities.supports_ocr && <Badge tone="deferred">OCR</Badge>}
                  {p.capabilities.supports_layout_pdf && <Badge tone="accent">版面坐标</Badge>}
                </div>

                <p className="text-[0.8125rem] leading-normal text-[var(--text-muted)]">
                  支持：{p.capabilities.extensions.join(" ")} · {p.reason || "就绪"}
                </p>
              </div>

              <div className="space-y-2 border-t border-[var(--border-divider)] pt-3">
                <div className="flex items-center justify-between gap-2">
                  {p.capabilities.requires_network ? (
                    <details className="min-w-0 flex-1">
                      <summary className="inline-flex cursor-pointer list-none items-center gap-1 text-[0.8125rem] font-medium text-[var(--accent-text-soft)] hover:underline">
                        <span>端点设置</span>
                        <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                      </summary>
                      <input
                        type="text"
                        value={parserEndpoints[p.provider_id] ?? p.config?.endpoint ?? ""}
                        onChange={(e) => onEndpointChange(p.provider_id, e.target.value)}
                        placeholder="https://parser-endpoint/api"
                        aria-label={`${p.provider_id} 服务端点 URL`}
                        className="ukb-field mt-2 min-h-8.5 w-full rounded-[10px] px-3 py-1.5 font-mono text-[0.8125rem] text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                      />
                    </details>
                  ) : (
                    <span className="text-[0.8125rem] text-[var(--text-muted)]">免配置即用</span>
                  )}

                  <div className="flex shrink-0 items-center gap-1.5">
                    {onSelectActiveProvider && (
                      <Button
                        variant={isActive ? "primary" : "secondary"}
                        size="xs"
                        disabled={isActive}
                        loading={activatingParserId === p.provider_id}
                        icon={isActive ? <Check className="h-3.5 w-3.5" aria-hidden="true" /> : undefined}
                        onClick={() => onSelectActiveProvider(p.provider_id)}
                      >
                        {isActive ? "当前首选" : "设为首选"}
                      </Button>
                    )}

                    <Button
                      variant="subtle"
                      size="xs"
                      loading={probingParserId === p.provider_id}
                      icon={<Radar className="h-3.5 w-3.5" aria-hidden="true" />}
                      onClick={() => onProbeParser(p.provider_id)}
                    >
                      探活测试
                    </Button>
                  </div>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
};
