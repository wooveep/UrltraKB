import React, { useId, useState } from "react";
import {
  CheckCircle2,
  Cloud,
  Download,
  Eye,
  EyeOff,
  FileArchive,
  FileStack,
  HardDrive,
  Radar,
  ScanEye,
  Upload,
} from "lucide-react";
import type {
  LocalOcrStatusResponse,
  OcrConfigValues,
  PaddleOcrTestResponse,
  ParserProviderStatus,
  VisionConfigValues,
  VisionTestResponse,
} from "../../api/types";
import { Badge, Button, Card, CardHeader, type BadgeTone } from "../ui";

export const PADDLE_OCR_DEFAULT_ENDPOINT =
  "https://paddleocr.aistudio-app.com/api/v2/ocr/jobs";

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
      display_name: "本机 LibreOffice（旧版 Office 自动转换）",
      extensions: [".doc", ".ppt", ".xls", ".docx", ".pptx", ".xlsx"],
      supports_layout_pdf: true,
      supports_ocr: false,
      requires_network: false,
      priority: 50,
    },
    available: false,
    health: "disabled",
    reason: "自动探测本机安装，失败自动降级内置轻量层",
  },
];

function healthTone(health: ParserProviderStatus["health"]): BadgeTone {
  if (health === "available") return "repaired";
  if (health === "degraded") return "warning";
  if (health === "unavailable") return "error";
  return "neutral";
}

function healthLabel(health: ParserProviderStatus["health"]): string {
  if (health === "available") return "就绪";
  if (health === "degraded") return "降级";
  if (health === "unavailable") return "未检测到";
  return "未启用";
}

export interface ParserSettingsPanelProps {
  parsers: ParserProviderStatus[];
  activeProvider: string;
  probingParserId: string | null;
  onProbeParser: (providerId: string) => void;
  onResetToBuiltin?: () => void;
  resettingProvider?: boolean;

  localOcrStatus?: LocalOcrStatusResponse | null;
  installingLocalOcr?: boolean;
  importingLocalOcr?: boolean;
  exportingLocalOcr?: boolean;
  onInstallLocalOcr: () => void;
  onImportLocalOcr: (manualPath?: string) => void;
  onExportLocalOcr: (manualPath?: string) => void;

  ocrConfig: OcrConfigValues;
  ocrHasKey: boolean;
  ocrApiKeyDraft: string;
  clearOcrKey: boolean;
  onOcrConfigChange: (patch: Partial<OcrConfigValues>) => void;
  onOcrApiKeyDraftChange: (value: string) => void;
  onClearOcrKeyToggle: (clear: boolean) => void;
  testingPaddleOcr?: boolean;
  paddleTestResult?: PaddleOcrTestResponse | null;
  onTestPaddleOcr: () => void;

  visionConfig: VisionConfigValues;
  visionHasKey: boolean;
  visionApiKeyDraft: string;
  clearVisionKey: boolean;
  mainModelName?: string;
  mainModelDeclaresImage?: boolean;
  onVisionConfigChange: (patch: Partial<VisionConfigValues>) => void;
  onVisionApiKeyDraftChange: (value: string) => void;
  onClearVisionKeyToggle: (clear: boolean) => void;
  testingVision?: boolean;
  visionTestResult?: VisionTestResponse | null;
  onTestVision: () => void;
}

export const ParserSettingsPanel: React.FC<ParserSettingsPanelProps> = ({
  parsers,
  activeProvider,
  probingParserId,
  onProbeParser,
  onResetToBuiltin,
  resettingProvider = false,

  localOcrStatus,
  installingLocalOcr = false,
  importingLocalOcr = false,
  exportingLocalOcr = false,
  onInstallLocalOcr,
  onImportLocalOcr,
  onExportLocalOcr,

  ocrConfig,
  ocrHasKey,
  ocrApiKeyDraft,
  clearOcrKey,
  onOcrConfigChange,
  onOcrApiKeyDraftChange,
  onClearOcrKeyToggle,
  testingPaddleOcr = false,
  paddleTestResult = null,
  onTestPaddleOcr,

  visionConfig,
  visionHasKey,
  visionApiKeyDraft,
  clearVisionKey,
  mainModelName,
  mainModelDeclaresImage = false,
  onVisionConfigChange,
  onVisionApiKeyDraftChange,
  onClearVisionKeyToggle,
  testingVision = false,
  visionTestResult = null,
  onTestVision,
}) => {
  const baseId = useId();
  const [showOcrKey, setShowOcrKey] = useState(false);
  const [showVisionKey, setShowVisionKey] = useState(false);
  const [manualImportPath, setManualImportPath] = useState("");
  const [manualExportPath, setManualExportPath] = useState("");

  const localBaseParsers = ["builtin_light", "local_libreoffice"]
    .map(
      (id) =>
        parsers.find((p) => p.provider_id === id) ??
        DEFAULT_PARSERS.find((p) => p.provider_id === id)!,
    )
    .filter(Boolean);

  const localOcrAvailable = Boolean(localOcrStatus?.available);
  const lockedInstalled = Boolean(localOcrStatus?.locked_profile.installed);
  const ocrReadyLabel =
    localOcrStatus?.active_source === "offline_package"
      ? "已就绪 · 离线包"
      : localOcrStatus?.active_source === "python_env"
        ? "已就绪 · Python 环境"
        : "未安装";

  const isLegacyExternalProvider =
    activeProvider !== "builtin_light" && activeProvider !== "local_libreoffice";
  const vlmConnectionReason = activeProvider === "vlm_ocr"
    ? parsers.find((provider) => provider.provider_id === activeProvider)?.reason
    : undefined;

  const visionVerified = Boolean(
    visionTestResult?.verified || visionConfig.verified_connection,
  );

  return (
    <div className="space-y-5">
      {/* Module 1: Local Base Parsers & Offline RapidOCR */}
      <Card padding="lg" className="space-y-5">
        <CardHeader
          title="本地解析与离线 OCR"
          subtitle="默认零外部依赖，电子版文档毫秒级直出；扫描件可在本机纯 CPU 离线识别"
          icon={<HardDrive className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
          actions={<Badge tone="repaired">轻量本机优先</Badge>}
        />

        {isLegacyExternalProvider && onResetToBuiltin && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-[var(--warning-border)] bg-[var(--warning-soft)] px-3.5 py-2.5 text-[0.8125rem] text-[var(--text-primary)]">
            <span>
              当前配置仍指定了旧版外部解析器{" "}
              <code className="font-mono text-xs">{activeProvider}</code>
              {vlmConnectionReason ? `。 ${vlmConnectionReason}` : "，可切回内置轻量默认。"}
            </span>
            <Button
              variant="secondary"
              size="xs"
              loading={resettingProvider}
              onClick={onResetToBuiltin}
            >
              切回内置轻量默认
            </Button>
          </div>
        )}

        {/* Builtin Light + Local LibreOffice compact status rows */}
        <div className="divide-y divide-[var(--border-divider)] rounded-[12px] border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
          {localBaseParsers.map((p) => (
            <div
              key={p.provider_id}
              className="flex flex-wrap items-center justify-between gap-3 px-4 py-3"
            >
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium text-[var(--text-primary)]">
                    {p.capabilities.display_name || p.provider_id}
                  </span>
                  <Badge tone={healthTone(p.health)} dot>
                    {healthLabel(p.health)}
                  </Badge>
                </div>
                <p className="text-xs leading-relaxed text-[var(--text-muted)]">
                  {p.reason || "就绪"} · 支持 {p.capabilities.extensions.join(" ")}
                </p>
              </div>
              <Button
                variant="subtle"
                size="xs"
                loading={probingParserId === p.provider_id}
                icon={<Radar className="h-3.5 w-3.5" aria-hidden="true" />}
                onClick={() => onProbeParser(p.provider_id)}
              >
                检测
              </Button>
            </div>
          ))}
        </div>

        {/* Offline CPU RapidOCR Distribution Management */}
        <div className="space-y-3.5 rounded-[12px] border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/45 p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <FileArchive className="h-4 w-4 text-[var(--text-secondary)]" aria-hidden="true" />
                <span className="text-sm font-semibold text-[var(--text-primary)]">
                  本地离线 OCR（RapidOCR · PP-OCRv4 ONNX）
                </span>
                <Badge tone={localOcrAvailable ? "repaired" : "neutral"} dot>
                  {ocrReadyLabel}
                </Badge>
              </div>
              <p className="text-[0.8125rem] leading-relaxed text-[var(--text-muted)]">
                {localOcrStatus?.install_hint ||
                  "纯 CPU 离线运行（约 120 MB），无需 PyTorch / GPU，适合内网与本地扫描件识别。"}
              </p>
              {localOcrStatus?.locked_profile.profile_id && (
                <p className="font-mono text-xs text-[var(--text-muted)]">
                  发行规格：{localOcrStatus.locked_profile.profile_id}
                  {lockedInstalled ? ` · ${localOcrStatus.locked_profile.path}` : ""}
                </p>
              )}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="secondary"
              size="xs"
              loading={importingLocalOcr}
              disabled={lockedInstalled}
              icon={<Upload className="h-3.5 w-3.5" aria-hidden="true" />}
              onClick={() => onImportLocalOcr()}
            >
              导入离线包 (.zip)
            </Button>

            {!lockedInstalled && (
              <Button
                variant="subtle"
                size="xs"
                loading={installingLocalOcr}
                disabled={localOcrStatus ? !localOcrStatus.can_install_online : false}
                icon={<Download className="h-3.5 w-3.5" aria-hidden="true" />}
                onClick={onInstallLocalOcr}
              >
                在线安装离线包
              </Button>
            )}

            {lockedInstalled && (
              <Button
                variant="subtle"
                size="xs"
                loading={exportingLocalOcr}
                icon={<Download className="h-3.5 w-3.5" aria-hidden="true" />}
                onClick={() => onExportLocalOcr()}
              >
                导出离线包 (.zip)
              </Button>
            )}
          </div>

          {localOcrStatus && !lockedInstalled && localOcrStatus.online_install_reason && (
            <p className="text-xs leading-relaxed text-[var(--text-muted)]">
              提示：{localOcrStatus.online_install_reason}
            </p>
          )}

          {/* Secondary manual path fallback (browser dev mode or direct path paste) */}
          <details className="pt-1 text-xs text-[var(--text-secondary)]">
            <summary className="cursor-pointer select-none font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]">
              手动指定离线包路径 / 导出路径
            </summary>
            <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label
                  htmlFor={`${baseId}-import-path`}
                  className="block text-xs font-medium text-[var(--text-secondary)]"
                >
                  导入离线包绝对路径 (.zip)
                </label>
                <div className="flex items-center gap-2">
                  <input
                    id={`${baseId}-import-path`}
                    type="text"
                    value={manualImportPath}
                    onChange={(e) => setManualImportPath(e.target.value)}
                    placeholder="/path/to/rapidocr-cpu-profile.zip"
                    autoCorrect="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    className="ukb-field min-h-8 flex-1 rounded-[8px] px-2.5 py-1 font-mono text-xs text-[var(--text-primary)]"
                  />
                  <Button
                    variant="secondary"
                    size="xs"
                    disabled={!manualImportPath.trim() || lockedInstalled}
                    loading={importingLocalOcr}
                    onClick={() => onImportLocalOcr(manualImportPath.trim())}
                  >
                    导入
                  </Button>
                </div>
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor={`${baseId}-export-path`}
                  className="block text-xs font-medium text-[var(--text-secondary)]"
                >
                  导出离线包保存路径 (.zip)
                </label>
                <div className="flex items-center gap-2">
                  <input
                    id={`${baseId}-export-path`}
                    type="text"
                    value={manualExportPath}
                    onChange={(e) => setManualExportPath(e.target.value)}
                    placeholder="/path/to/export-rapidocr.zip"
                    autoCorrect="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    className="ukb-field min-h-8 flex-1 rounded-[8px] px-2.5 py-1 font-mono text-xs text-[var(--text-primary)]"
                  />
                  <Button
                    variant="secondary"
                    size="xs"
                    disabled={!manualExportPath.trim() || !lockedInstalled}
                    loading={exportingLocalOcr}
                    onClick={() => onExportLocalOcr(manualExportPath.trim())}
                  >
                    导出
                  </Button>
                </div>
              </div>
            </div>
          </details>
        </div>
      </Card>

      {/* Module 2: OCR Routing & Baidu PaddleOCR (Sole Online OCR) */}
      <Card padding="lg" className="space-y-5">
        <CardHeader
          title="扫描件 OCR 与在线飞桨配置"
          subtitle="仅在 PDF 页面无可用文字层时触发；在线通道统一对接百度飞桨 OCR"
          icon={<Cloud className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
          actions={
            <Badge tone={ocrConfig.mode === "auto" ? "accent" : "neutral"}>
              {ocrConfig.mode === "off"
                ? "已关闭"
                : ocrConfig.backend === "cloud_full"
                  ? "在线飞桨 OCR"
                  : "本地 RapidOCR"}
            </Badge>
          }
        />

        {/* OCR Mode: 2 mutually exclusive radio choices */}
        <fieldset className="space-y-2.5">
          <legend className="text-xs font-medium text-[var(--text-secondary)]">
            OCR 触发策略
          </legend>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            {[
              {
                value: "off" as const,
                title: "关闭（仅提取文字层）",
                desc: "纯电子文档最快；扫描页仅保留原件，不触发 OCR",
              },
              {
                value: "auto" as const,
                title: "自动识别扫描页",
                desc: "遇到无文字层或扫描 PDF 页面时自动调用选定的 OCR 引擎",
              },
            ].map((option) => {
              const checked = ocrConfig.mode === option.value;
              const inputId = `${baseId}-ocr-mode-${option.value}`;
              return (
                <label
                  key={option.value}
                  htmlFor={inputId}
                  className={`flex cursor-pointer items-start gap-2.5 rounded-[10px] border p-3.5 transition-colors ${
                    checked
                      ? "border-[var(--text-primary)] bg-[var(--bg-surface)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/35 hover:border-[var(--border-strong)]"
                  }`}
                >
                  <input
                    id={inputId}
                    type="radio"
                    name={`${baseId}-ocr-mode`}
                    value={option.value}
                    checked={checked}
                    onChange={() => onOcrConfigChange({ mode: option.value })}
                    className="mt-0.5 accent-[var(--accent)]"
                  />
                  <span className="space-y-0.5">
                    <span className="block text-sm font-medium text-[var(--text-primary)]">
                      {option.title}
                    </span>
                    <span className="block text-xs leading-relaxed text-[var(--text-muted)]">
                      {option.desc}
                    </span>
                  </span>
                </label>
              );
            })}
          </div>
        </fieldset>

        {ocrConfig.mode === "auto" && (
          <div className="space-y-4 border-t border-[var(--border-divider)] pt-4">
            {/* OCR Engine choice: Local RapidOCR vs Baidu PaddleOCR */}
            <fieldset className="space-y-2.5">
              <legend className="text-xs font-medium text-[var(--text-secondary)]">
                OCR 引擎选择
              </legend>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                {[
                  {
                    value: "local_light" as const,
                    title: "本地离线 OCR（RapidOCR CPU）",
                    desc: "完全离线、零 API 费用；需先在上方导入或安装离线包",
                  },
                  {
                    value: "cloud_full" as const,
                    title: "在线飞桨 OCR（百度 AI Studio）",
                    desc: "中文复杂表格、数学公式与低清扫描件精度最高",
                  },
                ].map((option) => {
                  const checked = ocrConfig.backend === option.value;
                  const inputId = `${baseId}-ocr-backend-${option.value}`;
                  return (
                    <label
                      key={option.value}
                      htmlFor={inputId}
                      className={`flex cursor-pointer items-start gap-2.5 rounded-[10px] border p-3.5 transition-colors ${
                        checked
                          ? "border-[var(--text-primary)] bg-[var(--bg-surface)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/35 hover:border-[var(--border-strong)]"
                      }`}
                    >
                      <input
                        id={inputId}
                        type="radio"
                        name={`${baseId}-ocr-backend`}
                        value={option.value}
                        checked={checked}
                        onChange={() => onOcrConfigChange({ backend: option.value })}
                        className="mt-0.5 accent-[var(--accent)]"
                      />
                      <span className="space-y-0.5">
                        <span className="block text-sm font-medium text-[var(--text-primary)]">
                          {option.title}
                        </span>
                        <span className="block text-xs leading-relaxed text-[var(--text-muted)]">
                          {option.desc}
                        </span>
                      </span>
                    </label>
                  );
                })}
              </div>
            </fieldset>

            {ocrConfig.backend === "cloud_full" && (
              <div className="space-y-4 rounded-[12px] border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <FileStack
                      className="h-4 w-4 text-[var(--text-secondary)]"
                      aria-hidden="true"
                    />
                    <span className="text-sm font-semibold text-[var(--text-primary)]">
                      百度飞桨 OCR 接口配置
                    </span>
                  </div>
                  <Badge tone={ocrHasKey && !clearOcrKey ? "repaired" : "neutral"}>
                    {ocrHasKey && !clearOcrKey ? "已保存密钥 (0600)" : "未保存密钥"}
                  </Badge>
                </div>

                {/* PaddleOCR Model choice */}
                <fieldset className="space-y-2">
                  <legend className="text-xs font-medium text-[var(--text-secondary)]">
                    飞桨解析模型
                  </legend>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {[
                      {
                        value: "PaddleOCR-VL-1.6",
                        label: "PaddleOCR-VL-1.6（推荐）",
                        desc: "新一代视觉语言文档解析，表格/公式/中文复杂版面最优",
                      },
                      {
                        value: "PP-StructureV3",
                        label: "PP-StructureV3",
                        desc: "经典版面恢复与表格结构化流水线",
                      },
                    ].map((item) => {
                      const checked = (ocrConfig.model || "PaddleOCR-VL-1.6") === item.value;
                      const inputId = `${baseId}-paddle-model-${item.value}`;
                      return (
                        <label
                          key={item.value}
                          htmlFor={inputId}
                          className={`flex cursor-pointer items-start gap-2 rounded-[8px] border px-3 py-2.5 ${
                            checked
                              ? "border-[var(--text-primary)] bg-[var(--bg-elevated)]/40"
                              : "border-[var(--border-subtle)]"
                          }`}
                        >
                          <input
                            id={inputId}
                            type="radio"
                            name={`${baseId}-paddle-model`}
                            value={item.value}
                            checked={checked}
                            onChange={() => onOcrConfigChange({ model: item.value })}
                            className="mt-0.5 accent-[var(--accent)]"
                          />
                          <span className="space-y-0.5">
                            <span className="block font-mono text-xs font-semibold text-[var(--text-primary)]">
                              {item.label}
                            </span>
                            <span className="block text-xs text-[var(--text-muted)]">
                              {item.desc}
                            </span>
                          </span>
                        </label>
                      );
                    })}
                  </div>
                </fieldset>

                {/* PaddleOCR API Token */}
                <div className="space-y-1.5">
                  <label
                    htmlFor={`${baseId}-paddle-token`}
                    className="block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    飞桨 API Token
                  </label>
                  <div className="flex items-center gap-2">
                    <input
                      id={`${baseId}-paddle-token`}
                      type={showOcrKey ? "text" : "password"}
                      value={ocrApiKeyDraft}
                      onChange={(e) => {
                        onOcrApiKeyDraftChange(e.target.value);
                        if (clearOcrKey && e.target.value) onClearOcrKeyToggle(false);
                      }}
                      placeholder={
                        ocrHasKey && !clearOcrKey
                          ? "已保存（留空保持不变，输入新值即覆盖）"
                          : "粘贴百度 AI Studio / 飞桨 OCR Token"
                      }
                      autoComplete="new-password"
                      autoCorrect="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      className="ukb-field min-h-9 flex-1 rounded-[8px] px-3 py-1.5 font-mono text-xs text-[var(--text-primary)]"
                    />
                    <Button
                      variant="subtle"
                      size="xs"
                      aria-pressed={showOcrKey}
                      aria-label={showOcrKey ? "隐藏飞桨 API Token" : "显示飞桨 API Token"}
                      icon={
                        showOcrKey ? (
                          <EyeOff className="h-3.5 w-3.5" aria-hidden="true" />
                        ) : (
                          <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                        )
                      }
                      onClick={() => setShowOcrKey((v) => !v)}
                    >
                      {showOcrKey ? "隐藏" : "显示"}
                    </Button>
                    {ocrHasKey && (
                      <Button
                        variant="ghost"
                        size="xs"
                        onClick={() => {
                          onClearOcrKeyToggle(!clearOcrKey);
                          if (!clearOcrKey) onOcrApiKeyDraftChange("");
                        }}
                      >
                        {clearOcrKey ? "取消清除" : "清除密钥"}
                      </Button>
                    )}
                  </div>
                  <p className="text-xs text-[var(--text-muted)]">
                    密钥按端点配对保存在本机 .env（权限 0600），界面永不回传明文。
                  </p>
                </div>

                {/* Collapsible custom endpoint URL */}
                <details className="text-xs text-[var(--text-secondary)]">
                  <summary className="cursor-pointer select-none font-medium hover:text-[var(--text-primary)]">
                    高级：自定义飞桨兼容接口地址
                  </summary>
                  <div className="mt-2.5 space-y-1.5">
                    <label
                      htmlFor={`${baseId}-paddle-endpoint`}
                      className="block text-xs font-medium text-[var(--text-secondary)]"
                    >
                      飞桨 Jobs API 地址（仅允许 HTTPS）
                    </label>
                    <input
                      id={`${baseId}-paddle-endpoint`}
                      type="url"
                      value={ocrConfig.endpoint || PADDLE_OCR_DEFAULT_ENDPOINT}
                      onChange={(e) => onOcrConfigChange({ endpoint: e.target.value })}
                      placeholder={PADDLE_OCR_DEFAULT_ENDPOINT}
                      autoCorrect="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      className="ukb-field min-h-8.5 w-full rounded-[8px] px-3 py-1.5 font-mono text-xs text-[var(--text-primary)]"
                    />
                  </div>
                </details>

                <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border-divider)] pt-3">
                  <Button
                    variant="secondary"
                    size="xs"
                    loading={testingPaddleOcr}
                    icon={<Radar className="h-3.5 w-3.5" aria-hidden="true" />}
                    onClick={onTestPaddleOcr}
                  >
                    测试飞桨连接
                  </Button>
                  {paddleTestResult && (
                    <div
                      role="status"
                      aria-live="polite"
                      className={`text-xs font-medium ${
                        paddleTestResult.ok
                          ? "text-[var(--success-text)]"
                          : "text-[var(--danger-text)]"
                      }`}
                    >
                      {paddleTestResult.message}
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>
        )}
      </Card>

      {/* Module 3: Optional Vision LLM */}
      <Card padding="lg" className="space-y-4">
        <CardHeader
          title="模型视觉理解（可选）"
          subtitle="仅在开启并通过红蓝测试图实测后，对 PDF 图表/架构图调用多模态模型补充说明；普通纯文字文档不会消耗视觉调用"
          icon={<ScanEye className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
          actions={
            <Badge tone={visionConfig.enabled ? (visionVerified ? "repaired" : "warning") : "neutral"}>
              {!visionConfig.enabled ? "未启用" : visionVerified ? "已通过实测" : "待实测"}
            </Badge>
          }
        />

        <div className="flex items-center justify-between gap-4 rounded-[10px] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 py-3">
          <label
            htmlFor={`${baseId}-vision-enabled`}
            className="cursor-pointer space-y-0.5 text-sm font-medium text-[var(--text-primary)]"
          >
            <span>启用多模态 LLM 视觉理解</span>
            <span className="block text-xs font-normal text-[var(--text-muted)]">
              关闭时完全不发送图像给任何 LLM；开启后必须通过红蓝测试图验证才会真正生效
            </span>
          </label>
          <input
            id={`${baseId}-vision-enabled`}
            type="checkbox"
            role="switch"
            {...({ switch: "" } as Record<string, string>)}
            checked={visionConfig.enabled}
            onChange={(e) => onVisionConfigChange({ enabled: e.target.checked })}
            className="h-4.5 w-8 shrink-0 cursor-pointer accent-[var(--accent)]"
          />
        </div>

        {visionConfig.enabled && (
          <div className="space-y-4 rounded-[12px] border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4">
            <fieldset className="space-y-2">
              <legend className="text-xs font-medium text-[var(--text-secondary)]">
                视觉模型来源
              </legend>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                {[
                  {
                    value: "reuse_main" as const,
                    title: "复用当前主模型",
                    desc: mainModelName
                      ? `当前主模型：${mainModelName}（${
                          mainModelDeclaresImage
                            ? "目录已声明支持图像输入"
                            : "目录未声明图像能力，请点击下方实测确认"
                        }）`
                      : "复用配置中心「模型」页的当前默认模型",
                  },
                  {
                    value: "dedicated" as const,
                    title: "专用视觉模型",
                    desc: "单独指定支持视觉的 OpenAI 兼容模型与独立密钥",
                  },
                ].map((opt) => {
                  const checked = visionConfig.source === opt.value;
                  const inputId = `${baseId}-vision-src-${opt.value}`;
                  return (
                    <label
                      key={opt.value}
                      htmlFor={inputId}
                      className={`flex cursor-pointer items-start gap-2.5 rounded-[10px] border p-3 ${
                        checked
                          ? "border-[var(--text-primary)] bg-[var(--bg-elevated)]/40"
                          : "border-[var(--border-subtle)]"
                      }`}
                    >
                      <input
                        id={inputId}
                        type="radio"
                        name={`${baseId}-vision-source`}
                        value={opt.value}
                        checked={checked}
                        onChange={() =>
                          onVisionConfigChange({ source: opt.value, verified_connection: null })
                        }
                        className="mt-0.5 accent-[var(--accent)]"
                      />
                      <span className="space-y-0.5">
                        <span className="block text-sm font-medium text-[var(--text-primary)]">
                          {opt.title}
                        </span>
                        <span className="block text-xs leading-relaxed text-[var(--text-muted)]">
                          {opt.desc}
                        </span>
                      </span>
                    </label>
                  );
                })}
              </div>
            </fieldset>

            {visionConfig.source === "dedicated" && (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <label
                    htmlFor={`${baseId}-vision-model`}
                    className="block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    视觉模型 ID
                  </label>
                  <input
                    id={`${baseId}-vision-model`}
                    type="text"
                    value={visionConfig.model}
                    onChange={(e) =>
                      onVisionConfigChange({
                        model: e.target.value,
                        verified_connection: null,
                      })
                    }
                    placeholder="例如：openai/gpt-4.1-mini 或 qwen-vl-max"
                    autoCorrect="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    className="ukb-field min-h-9 w-full rounded-[8px] px-3 py-1.5 font-mono text-xs text-[var(--text-primary)]"
                  />
                </div>

                <div className="space-y-1.5">
                  <label
                    htmlFor={`${baseId}-vision-endpoint`}
                    className="block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    接口地址（HTTPS）
                  </label>
                  <input
                    id={`${baseId}-vision-endpoint`}
                    type="url"
                    value={visionConfig.endpoint ?? ""}
                    onChange={(e) =>
                      onVisionConfigChange({
                        endpoint: e.target.value || null,
                        verified_connection: null,
                      })
                    }
                    placeholder="https://api.example.com/v1"
                    autoCorrect="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    className="ukb-field min-h-9 w-full rounded-[8px] px-3 py-1.5 font-mono text-xs text-[var(--text-primary)]"
                  />
                </div>

                <div className="space-y-1.5 sm:col-span-2">
                  <div className="flex items-center justify-between gap-2">
                    <label
                      htmlFor={`${baseId}-vision-key`}
                      className="block text-xs font-medium text-[var(--text-secondary)]"
                    >
                      专用视觉 API 密钥
                    </label>
                    <Badge tone={visionHasKey && !clearVisionKey ? "repaired" : "neutral"}>
                      {visionHasKey && !clearVisionKey ? "已保存密钥 (0600)" : "未保存密钥"}
                    </Badge>
                  </div>
                  <div className="flex items-center gap-2">
                    <input
                      id={`${baseId}-vision-key`}
                      type={showVisionKey ? "text" : "password"}
                      value={visionApiKeyDraft}
                      onChange={(e) => {
                        onVisionApiKeyDraftChange(e.target.value);
                        if (clearVisionKey && e.target.value) onClearVisionKeyToggle(false);
                      }}
                      placeholder={
                        visionHasKey && !clearVisionKey
                          ? "已保存（留空保持不变，输入新值即覆盖）"
                          : "输入专用视觉模型 API Key"
                      }
                      autoComplete="new-password"
                      autoCorrect="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      className="ukb-field min-h-9 flex-1 rounded-[8px] px-3 py-1.5 font-mono text-xs text-[var(--text-primary)]"
                    />
                    <Button
                      variant="subtle"
                      size="xs"
                      aria-pressed={showVisionKey}
                      aria-label={showVisionKey ? "隐藏视觉 API 密钥" : "显示视觉 API 密钥"}
                      icon={
                        showVisionKey ? (
                          <EyeOff className="h-3.5 w-3.5" aria-hidden="true" />
                        ) : (
                          <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                        )
                      }
                      onClick={() => setShowVisionKey((v) => !v)}
                    >
                      {showVisionKey ? "隐藏" : "显示"}
                    </Button>
                    {visionHasKey && (
                      <Button
                        variant="ghost"
                        size="xs"
                        onClick={() => {
                          onClearVisionKeyToggle(!clearVisionKey);
                          if (!clearVisionKey) onVisionApiKeyDraftChange("");
                        }}
                      >
                        {clearVisionKey ? "取消清除" : "清除密钥"}
                      </Button>
                    )}
                  </div>
                </div>
              </div>
            )}

            <div className="flex flex-wrap items-end justify-between gap-4 border-t border-[var(--border-divider)] pt-3">
              <div className="space-y-1">
                <label
                  htmlFor={`${baseId}-vision-max-calls`}
                  className="block text-xs font-medium text-[var(--text-secondary)]"
                >
                  单文档视觉调用上限
                </label>
                <input
                  id={`${baseId}-vision-max-calls`}
                  type="number"
                  min={1}
                  max={1000}
                  value={visionConfig.max_calls}
                  onChange={(e) => {
                    const parsed = Number.parseInt(e.target.value, 10);
                    if (!Number.isNaN(parsed)) {
                      onVisionConfigChange({
                        max_calls: Math.max(1, Math.min(1000, parsed)),
                      });
                    }
                  }}
                  className="ukb-field min-h-8.5 w-28 rounded-[8px] px-2.5 py-1 font-mono text-xs text-[var(--text-primary)]"
                />
              </div>

              <div className="flex flex-wrap items-center gap-3">
                {visionTestResult && (
                  <div
                    role="status"
                    aria-live="polite"
                    className={`flex items-center gap-1.5 text-xs font-medium ${
                      visionTestResult.verified
                        ? "text-[var(--success-text)]"
                        : "text-[var(--danger-text)]"
                    }`}
                  >
                    {visionTestResult.verified && (
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    )}
                    <span>{visionTestResult.message}</span>
                  </div>
                )}

                <Button
                  variant="secondary"
                  size="xs"
                  loading={testingVision}
                  icon={<ScanEye className="h-3.5 w-3.5" aria-hidden="true" />}
                  onClick={onTestVision}
                >
                  实测视觉能力（红蓝测试图）
                </Button>
              </div>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
};
