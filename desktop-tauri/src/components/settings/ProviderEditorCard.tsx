import React, { useMemo, useState } from "react";
import { CheckCircle2, Play, XCircle } from "lucide-react";
import { apiClient } from "../../api/client";
import type {
  ApiProtocol,
  ProviderModelEntry,
  ProviderUpsertPayload,
} from "../../api/providerTypes";
import { Badge, Button, Select, type SelectOption } from "../ui";
import { ApiKeyInput } from "./ApiKeyInput";
import { ModelListEditor, validateModelEntries } from "./ModelListEditor";
import {
  buildLiteLlmModelId,
  isValidHttpUrl,
  PROTOCOL_OPTIONS,
  PROTOCOL_PLACEHOLDERS,
} from "./providerCatalog";

export interface ProviderEditorCardProps {
  providerId: string;
  displayName: string;
  declared: boolean;
  hideTitle?: boolean;
  initialProtocol: ApiProtocol;
  initialBaseUrl: string;
  defaultBaseUrl?: string | null;
  keyRequired: boolean;
  hasSavedKey: boolean;
  maskedSavedKey?: string | null;
  initialModels: ProviderModelEntry[];
  defaultCatalogModels?: ProviderModelEntry[];
  initialActiveModel: string;
  activeKb?: string;
  submitLabel?: string;
  onSave: (providerId: string, payload: ProviderUpsertPayload) => Promise<void>;
  onCancel: () => void;
  onBusyChange?: (busy: boolean) => void;
}

export const ProviderEditorCard: React.FC<ProviderEditorCardProps> = ({
  providerId,
  displayName,
  declared,
  hideTitle = false,
  initialProtocol,
  initialBaseUrl,
  defaultBaseUrl,
  keyRequired,
  hasSavedKey,
  maskedSavedKey,
  initialModels,
  defaultCatalogModels,
  initialActiveModel,
  activeKb,
  submitLabel = "保存",
  onSave,
  onCancel,
  onBusyChange,
}) => {
  const [nameDraft, setNameDraft] = useState(displayName);
  const [protocol, setProtocol] = useState<ApiProtocol>(initialProtocol);
  const [baseUrl, setBaseUrl] = useState(initialBaseUrl);
  const [keyDraft, setKeyDraft] = useState("");
  const [clearSavedKey, setClearSavedKey] = useState(false);
  const [models, setModels] = useState<ProviderModelEntry[]>(initialModels);
  const [activeModel, setActiveModel] = useState(
    initialActiveModel || initialModels[0]?.id || "",
  );
  const [saving, setSaving] = useState(false);
  const [listBusy, setListBusy] = useState(false);
  const [testing, setTesting] = useState(false);
  const [saveErr, setSaveErr] = useState<string | null>(null);
  const [probeStatus, setProbeStatus] = useState<{
    ok: boolean;
    text: string;
    latencyMs?: number;
  } | null>(null);

  const effectiveSavedKey = hasSavedKey && !clearSavedKey;
  const trimmedKey = keyDraft.trim();
  const trimmedBase = baseUrl.trim();
  const baseUrlInvalid = trimmedBase.length > 0 && !isValidHttpUrl(trimmedBase);
  const modelError = validateModelEntries(models);
  const modelsOverridden = Boolean(
    defaultCatalogModels &&
      JSON.stringify(models.map((m) => m.id)) !==
        JSON.stringify(defaultCatalogModels.map((m) => m.id)),
  );

  const modelOptions = useMemo<SelectOption[]>(() => {
    const valid = models.filter((m) => m.id.trim());
    return valid.map((m) => ({
      value: m.id.trim(),
      label: m.name?.trim() || m.id.trim(),
      meta: m.name?.trim() ? m.id.trim() : undefined,
    }));
  }, [models]);

  const effectiveActiveModel = useMemo(() => {
    const validIds = models.map((m) => m.id.trim()).filter(Boolean);
    if (activeModel && validIds.includes(activeModel)) return activeModel;
    return validIds[0] || "";
  }, [activeModel, models]);

  const busy = saving || listBusy;
  const canSubmit = !busy && !baseUrlInvalid && !modelError && (!declared || models.length > 0);

  const handleTest = async () => {
    setTesting(true);
    setProbeStatus(null);
    const started = performance.now();
    try {
      const targetModel = buildLiteLlmModelId(
        providerId,
        effectiveActiveModel || models[0]?.id || "",
        protocol,
        trimmedBase || defaultBaseUrl || undefined,
      );
      const res = await apiClient.testModelConnection({
        kb: activeKb || undefined,
        model: targetModel || undefined,
        api_key: trimmedKey || undefined,
        api_base: trimmedBase || defaultBaseUrl || undefined,
        provider_id: providerId,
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
        text: err instanceof Error ? err.message : "模型连通测试失败",
      });
    } finally {
      setTesting(false);
    }
  };

  const handleApply = async () => {
    if (!canSubmit) return;
    setSaving(true);
    onBusyChange?.(true);
    setSaveErr(null);
    try {
      await onSave(providerId, {
        display_name: nameDraft.trim() || displayName,
        declared,
        api_protocol: protocol,
        base_url: trimmedBase || defaultBaseUrl || undefined,
        models: models.filter((m) => m.id.trim()),
        ...(trimmedKey ? { api_key: trimmedKey } : {}),
        ...(clearSavedKey && !trimmedKey ? { clear_api_key: true } : {}),
        active_model: effectiveActiveModel || undefined,
        set_active: true,
      });
    } catch (err) {
      setSaveErr(err instanceof Error ? err.message : "保存模型配置失败");
    } finally {
      setSaving(false);
      onBusyChange?.(false);
    }
  };

  return (
    <div className="space-y-3.5 rounded-[14px] bg-[var(--bg-elevated)] p-4">
      {!hideTitle && (
        <div className="flex items-baseline gap-2">
          <span className="text-sm font-medium text-[var(--text-primary)]">{displayName}</span>
          {providerId !== displayName && (
            <span className="font-mono text-xs text-[var(--text-muted)]">{providerId}</span>
          )}
        </div>
      )}

      {/* Primary Field: Write-only API Key */}
      <div className="space-y-1.5">
        <label
          htmlFor={`provider-key-${providerId}`}
          className="block text-xs font-medium text-[var(--text-secondary)]"
        >
          API 密钥 {!keyRequired && <span className="font-normal text-[var(--text-muted)]">（本地服务可留空）</span>}
        </label>
        <ApiKeyInput
          id={`provider-key-${providerId}`}
          value={keyDraft}
          onChange={(v) => {
            setKeyDraft(v);
            if (v) setClearSavedKey(false);
            setSaveErr(null);
          }}
          savedMasked={effectiveSavedKey ? (maskedSavedKey || "••••••••••••") : null}
          onClearSaved={effectiveSavedKey ? () => setClearSavedKey(true) : undefined}
          placeholder={keyRequired ? "输入 API 密钥" : "可选（本地 Ollama 通常无需密钥）"}
          ariaLabel="API 密钥"
          disabled={saving}
        />
        <p className="text-xs text-[var(--text-muted)]">
          {trimmedKey && effectiveSavedKey
            ? "点击保存将替换已保存的 API 密钥（本地 0600 仅当前用户可读）。"
            : clearSavedKey
              ? "点击保存将清除已保存的 API 密钥。"
              : effectiveSavedKey
                ? "使用已保存的 API 密钥（本地 0600 仅当前用户可读，接口永不回传明文）。"
                : "API Key 保存在本地仅当前用户可读 (0600)，接口永不回传明文。"}
        </p>
      </div>

      {/* Default Model Picker */}
      {modelOptions.length > 0 && (
        <div className="space-y-1.5">
          <span className="block text-xs font-medium text-[var(--text-secondary)]">默认模型</span>
          <Select
            value={effectiveActiveModel}
            onValueChange={setActiveModel}
            options={modelOptions}
            placeholder="选择默认模型"
            ariaLabel="默认模型"
            disabled={saving}
          />
        </div>
      )}

      {/* Progressive Disclosure: Customized Settings (Base URL, Protocol, Model Catalog) */}
      <details className="border-t border-[var(--border-divider)] pt-3">
        <summary className="ukb-disclosure-summary inline-flex cursor-pointer list-none items-center gap-1.5 rounded-[8px] px-1 py-0.5 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]">
          自定义设置
        </summary>

        <div className="mt-3 space-y-3.5">
          {declared && (
            <div className="space-y-1.5">
              <label
                htmlFor={`provider-name-${providerId}`}
                className="block text-xs font-medium text-[var(--text-secondary)]"
              >
                显示名称
              </label>
              <input
                id={`provider-name-${providerId}`}
                type="text"
                value={nameDraft}
                disabled={saving}
                placeholder={providerId}
                onChange={(e) => setNameDraft(e.target.value)}
                className="ukb-field h-9 w-full rounded-[10px] px-3 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
              />
            </div>
          )}

          <div className="space-y-1.5">
            <label
              htmlFor={`provider-base-${providerId}`}
              className="block text-xs font-medium text-[var(--text-secondary)]"
            >
              API 地址
            </label>
            <input
              id={`provider-base-${providerId}`}
              type="text"
              value={baseUrl}
              disabled={saving}
              placeholder={defaultBaseUrl || PROTOCOL_PLACEHOLDERS[protocol]}
              aria-invalid={baseUrlInvalid}
              onChange={(e) => setBaseUrl(e.target.value)}
              className="ukb-field h-9 w-full rounded-[10px] px-3 font-mono text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
            {baseUrlInvalid && (
              <p className="text-xs text-[var(--status-error)]">请输入有效的 HTTP 或 HTTPS 地址。</p>
            )}
          </div>

          {declared && (
            <div className="space-y-1.5">
              <span className="block text-xs font-medium text-[var(--text-secondary)]">
                API 协议
              </span>
              <Select
                value={protocol}
                onValueChange={(v) => setProtocol(v as ApiProtocol)}
                options={PROTOCOL_OPTIONS}
                ariaLabel="API 协议"
                disabled={saving}
              />
            </div>
          )}

          <ModelListEditor
            models={models}
            onChange={setModels}
            overridden={defaultCatalogModels ? modelsOverridden : undefined}
            onReset={
              defaultCatalogModels ? () => setModels([...defaultCatalogModels]) : undefined
            }
            providerId={providerId}
            baseUrl={trimmedBase || defaultBaseUrl || undefined}
            apiProtocol={protocol}
            apiKey={trimmedKey || undefined}
            probeBlockedReason={baseUrlInvalid ? "请先填写有效的 API 地址" : undefined}
            disabled={saving}
            onBusyChange={(b) => {
              setListBusy(b);
              onBusyChange?.(saving || b);
            }}
          />
        </div>
      </details>

      {/* Live Draft Connection Probe Strip */}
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

      {saveErr && (
        <p role="alert" className="text-xs text-[var(--status-error)]">
          {saveErr}
        </p>
      )}
      {!saveErr && modelError && <p className="text-xs text-[var(--text-muted)]">{modelError}</p>}

      {/* Clean EditorFooter */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
        <Button
          variant="secondary"
          size="xs"
          loading={testing}
          disabled={saving || baseUrlInvalid}
          icon={<Play className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />}
          onClick={() => void handleTest()}
        >
          测试连接
        </Button>

        <div className="flex items-center gap-2">
          <Button variant="ghost" size="sm" disabled={saving} onClick={onCancel}>
            取消
          </Button>
          <Button
            variant="primary"
            size="sm"
            loading={saving}
            disabled={!canSubmit}
            onClick={() => void handleApply()}
          >
            {saving ? "保存中…" : submitLabel}
          </Button>
        </div>
      </div>
    </div>
  );
};
