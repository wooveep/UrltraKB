import React, { useState } from "react";
import { CheckCircle2, Play, XCircle } from "lucide-react";
import { apiClient } from "../../api/client";
import type {
  ApiProtocol,
  ProviderModelEntry,
  ProviderUpsertPayload,
} from "../../api/providerTypes";
import { Badge, Button, Select } from "../ui";
import { ApiKeyInput } from "./ApiKeyInput";
import { ModelListEditor, validateModelEntries } from "./ModelListEditor";
import {
  buildLiteLlmModelId,
  isValidHttpUrl,
  PROTOCOL_OPTIONS,
  PROTOCOL_PLACEHOLDERS,
  PROVIDER_ROUTE_PATTERN,
} from "./providerCatalog";

export interface CustomProviderCardProps {
  takenIds: readonly string[];
  activeKb?: string;
  onCreate: (providerId: string, payload: ProviderUpsertPayload) => Promise<void>;
  onCancel: () => void;
  onBusyChange?: (busy: boolean) => void;
}

/**
 * Hand-declared custom model API form modeled directly on DeepSeek Harness `CustomProviderCard`:
 * - Provider ID (lowercase slug validation + uniqueness)
 * - Display name
 * - Base URL (HTTP/HTTPS validation + protocol-specific placeholder)
 * - API protocol (`OpenAI Chat Completions`, `OpenAI Responses`, `Anthropic Messages`, `Gemini API`)
 * - API key (`ApiKeyInput` with reveal/hide)
 * - Live-discoverable Model list (`获取可用模型` + manual `+ 添加模型`)
 * - Actionable single gate hint + unsaved draft `测试连接` + `创建提供商`
 */
export const CustomProviderCard: React.FC<CustomProviderCardProps> = ({
  takenIds,
  activeKb,
  onCreate,
  onCancel,
  onBusyChange,
}) => {
  const [route, setRoute] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [protocol, setProtocol] = useState<ApiProtocol>("openai-completions");
  const [keyDraft, setKeyDraft] = useState("");
  const [models, setModels] = useState<ProviderModelEntry[]>([]);
  const [creating, setCreating] = useState(false);
  const [listBusy, setListBusy] = useState(false);
  const [testing, setTesting] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [probeStatus, setProbeStatus] = useState<{
    ok: boolean;
    text: string;
    latencyMs?: number;
  } | null>(null);

  const normalizedRoute = route.trim();
  const normalizedBaseUrl = baseUrl.trim();
  const routeInvalid = normalizedRoute.length > 0 && !PROVIDER_ROUTE_PATTERN.test(normalizedRoute);
  const routeTaken = normalizedRoute.length > 0 && takenIds.includes(normalizedRoute);
  const baseUrlInvalid = normalizedBaseUrl.length > 0 && !isValidHttpUrl(normalizedBaseUrl);
  const modelError = validateModelEntries(models);

  const ready =
    normalizedRoute.length > 0 &&
    !routeInvalid &&
    !routeTaken &&
    normalizedBaseUrl.length > 0 &&
    !baseUrlInvalid &&
    models.length > 0 &&
    !modelError;

  const gateHint =
    failure || ready || !normalizedRoute || routeInvalid || routeTaken || baseUrlInvalid
      ? null
      : !normalizedBaseUrl
        ? "自定义模型 API 需要填写 API 地址。"
        : modelError
          ? modelError
          : "自定义模型 API 至少需要一个模型（可点击“获取可用模型”或手动添加）。";

  const handleTest = async () => {
    if (!normalizedBaseUrl || baseUrlInvalid) return;
    setTesting(true);
    setProbeStatus(null);
    const started = performance.now();
    try {
      const firstModel = models.find((m) => m.id.trim())?.id.trim() || "";
      const targetModel = firstModel
        ? buildLiteLlmModelId(normalizedRoute || "custom", firstModel, protocol, normalizedBaseUrl)
        : undefined;
      const res = await apiClient.testModelConnection({
        kb: activeKb || undefined,
        model: targetModel,
        api_key: keyDraft.trim() || undefined,
        api_base: normalizedBaseUrl,
        provider_id: normalizedRoute || "custom",
        api_protocol: protocol,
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
        text: err instanceof Error ? err.message : "连通性测试失败",
      });
    } finally {
      setTesting(false);
    }
  };

  const handleSubmit = async () => {
    if (!ready || creating || listBusy) return;
    setCreating(true);
    onBusyChange?.(true);
    setFailure(null);
    try {
      const cleanModels = models.filter((m) => m.id.trim());
      await onCreate(normalizedRoute, {
        display_name: displayName.trim() || normalizedRoute,
        declared: true,
        api_protocol: protocol,
        base_url: normalizedBaseUrl,
        models: cleanModels,
        ...(keyDraft.trim() ? { api_key: keyDraft.trim() } : {}),
        active_model: cleanModels[0]?.id,
        set_active: true,
      });
    } catch (err) {
      setFailure(err instanceof Error ? err.message : "创建自定义提供商失败");
    } finally {
      setCreating(false);
      onBusyChange?.(false);
    }
  };

  return (
    <div className="space-y-3.5">
      <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
        <div className="space-y-1.5">
          <label
            htmlFor="custom-provider-route"
            className="block text-xs font-medium text-[var(--text-secondary)]"
          >
            Provider ID
          </label>
          <input
            id="custom-provider-route"
            type="text"
            value={route}
            disabled={creating}
            placeholder="例如：ocloud-gateway"
            aria-invalid={routeInvalid || routeTaken}
            onChange={(e) => {
              setRoute(e.target.value);
              setFailure(null);
            }}
            className="ukb-field h-9 w-full rounded-[10px] px-3 font-mono text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
          />
          {routeInvalid || routeTaken ? (
            <p className="text-xs text-[var(--status-error)]">
              {routeInvalid
                ? "需以小写字母开头，之后可用小写字母、数字和短横线。"
                : "已有提供商使用了这个 ID。"}
            </p>
          ) : (
            <p className="text-xs text-[var(--text-muted)]">
              以小写字母开头的唯一标识，用于路由与隔离本地凭据。
            </p>
          )}
        </div>

        <div className="space-y-1.5">
          <label
            htmlFor="custom-provider-name"
            className="block text-xs font-medium text-[var(--text-secondary)]"
          >
            显示名称
          </label>
          <input
            id="custom-provider-name"
            type="text"
            value={displayName}
            disabled={creating}
            placeholder={normalizedRoute || "例如：企业私有网关"}
            onChange={(e) => setDisplayName(e.target.value)}
            className="ukb-field h-9 w-full rounded-[10px] px-3 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
          />
          <p className="text-xs text-[var(--text-muted)]">留空时默认使用 Provider ID。</p>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
        <div className="space-y-1.5">
          <label
            htmlFor="custom-provider-baseurl"
            className="block text-xs font-medium text-[var(--text-secondary)]"
          >
            API 地址
          </label>
          <input
            id="custom-provider-baseurl"
            type="text"
            value={baseUrl}
            disabled={creating}
            placeholder={PROTOCOL_PLACEHOLDERS[protocol]}
            aria-invalid={baseUrlInvalid}
            onChange={(e) => setBaseUrl(e.target.value)}
            className="ukb-field h-9 w-full rounded-[10px] px-3 font-mono text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
          />
          {baseUrlInvalid && (
            <p className="text-xs text-[var(--status-error)]">请输入有效的 HTTP 或 HTTPS 地址。</p>
          )}
        </div>

        <div className="space-y-1.5">
          <span className="block text-xs font-medium text-[var(--text-secondary)]">API 协议</span>
          <Select
            value={protocol}
            onValueChange={(v) => setProtocol(v as ApiProtocol)}
            options={PROTOCOL_OPTIONS}
            ariaLabel="API 协议"
            disabled={creating}
          />
        </div>
      </div>

      <div className="space-y-1.5">
        <label
          htmlFor="custom-provider-apikey"
          className="block text-xs font-medium text-[var(--text-secondary)]"
        >
          API 密钥
        </label>
        <ApiKeyInput
          id="custom-provider-apikey"
          value={keyDraft}
          onChange={setKeyDraft}
          placeholder="输入 API 密钥（无需鉴权的本地服务可留空）"
          ariaLabel="自定义提供商 API 密钥"
          disabled={creating}
        />
      </div>

      <ModelListEditor
        models={models}
        onChange={setModels}
        baseUrl={normalizedBaseUrl || undefined}
        apiProtocol={protocol}
        apiKey={keyDraft.trim() || undefined}
        probeBlockedReason={baseUrlInvalid ? "请先填写有效的 API 地址" : undefined}
        disabled={creating}
        onBusyChange={(b) => {
          setListBusy(b);
          onBusyChange?.(creating || b);
        }}
      />

      {probeStatus && (
        <div
          className={`ukb-semantic-card flex flex-wrap items-center gap-2 rounded-[10px] px-3 py-2 text-xs ${
            probeStatus.ok ? "ukb-semantic-repaired" : "ukb-semantic-error"
          }`}
        >
          {probeStatus.ok ? (
            <CheckCircle2
              className="h-3.5 w-3.5 shrink-0 text-[var(--status-repaired)]"
              aria-hidden="true"
            />
          ) : (
            <XCircle
              className="h-3.5 w-3.5 shrink-0 text-[var(--status-error)]"
              aria-hidden="true"
            />
          )}
          <span className="font-medium text-[var(--text-primary)]">{probeStatus.text}</span>
          {probeStatus.latencyMs != null && <Badge tone="neutral">{probeStatus.latencyMs} ms</Badge>}
        </div>
      )}

      {failure && (
        <p role="alert" className="text-xs text-[var(--status-error)]">
          {failure}
        </p>
      )}
      {gateHint && <p className="text-xs text-[var(--text-muted)]">{gateHint}</p>}

      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
        <Button
          variant="secondary"
          size="xs"
          loading={testing}
          disabled={creating || !normalizedBaseUrl || baseUrlInvalid || models.length === 0}
          icon={<Play className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />}
          onClick={() => void handleTest()}
        >
          测试连接
        </Button>

        <div className="flex items-center gap-2">
          <Button variant="ghost" size="sm" disabled={creating} onClick={onCancel}>
            取消
          </Button>
          <Button
            variant="primary"
            size="sm"
            loading={creating}
            disabled={!ready || creating || listBusy}
            onClick={() => void handleSubmit()}
          >
            {creating ? "创建中…" : "创建提供商"}
          </Button>
        </div>
      </div>
    </div>
  );
};
