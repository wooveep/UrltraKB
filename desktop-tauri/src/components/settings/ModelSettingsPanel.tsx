import React, { useId, useMemo, useState } from "react";
import { Check, Languages, Plus } from "lucide-react";
import type {
  BuiltinProviderCatalogItem,
  ModelProviderRecord,
  ProviderUpsertPayload,
} from "../../api/providerTypes";
import { Badge, Button, Modal, SegmentedControl, Select, type SelectOption } from "../ui";
import { CustomProviderCard } from "./CustomProviderCard";
import { FALLBACK_CATALOG, getProtocolLabel } from "./providerCatalog";
import { ProviderEditorCard } from "./ProviderEditorCard";

const DEFAULT_LANGUAGE_OPTIONS: SelectOption[] = [
  {
    value: "zh-CN",
    label: "简体中文 (zh-CN)",
    description: "默认中文知识编译、概念词条与溯源问答",
    group: "常用编译语言",
  },
  {
    value: "en-US",
    label: "English (en-US)",
    description: "English wiki summaries, entities, and citations",
    group: "常用编译语言",
  },
  {
    value: "zh-TW",
    label: "繁體中文 (zh-TW)",
    description: "繁體中文知識條目與概念摘要",
    group: "常用编译语言",
  },
  {
    value: "ja-JP",
    label: "日本語 (ja-JP)",
    description: "日本語での Wiki 生成と要約",
    group: "常用编译语言",
  },
];

type AddMode = "catalog" | "custom";

export interface ModelSettingsPanelProps {
  activeKb?: string;
  providers: ModelProviderRecord[];
  catalog: BuiltinProviderCatalogItem[];
  language: string;
  onLanguageChange: (val: string) => void;
  onUpsertProvider: (providerId: string, payload: ProviderUpsertPayload) => Promise<void>;
  onDeleteProvider: (providerId: string) => Promise<void>;
  onActivateProvider: (providerId: string, modelId?: string) => Promise<void>;
}

/**
 * Provider-first model configuration surface modeled on DeepSeek Harness (`ModelsSection`):
 * - Clean roster of configured providers with 8px semantic credential dots, `自定义` tag,
 *   active model indicator, and one expanded inline editor card at a time.
 * - First-run posture: when no provider has a key yet, surfaces a ready setup card immediately.
 * - Unified full-width dashed `+ 添加模型提供商` slot opening a 2-mode sliding `SegmentedControl`
 *   (`第三方模型提供商` vs `自定义模型 API`) that preserves drafts across mode switches.
 */
export const ModelSettingsPanel: React.FC<ModelSettingsPanelProps> = ({
  activeKb,
  providers,
  catalog,
  language,
  onLanguageChange,
  onUpsertProvider,
  onDeleteProvider,
  onActivateProvider,
}) => {
  const effectiveCatalog = catalog.length > 0 ? catalog : FALLBACK_CATALOG;
  const catalogById = useMemo(
    () => new Map(effectiveCatalog.map((item) => [item.id, item])),
    [effectiveCatalog],
  );

  const configuredIds = useMemo(() => new Set(providers.map((p) => p.id)), [providers]);
  const addableCatalog = useMemo(
    () => effectiveCatalog.filter((item) => !configuredIds.has(item.id)),
    [effectiveCatalog, configuredIds],
  );

  const anyUsable = useMemo(
    () => providers.some((p) => !p.key_required || p.has_api_key),
    [providers],
  );

  const addId = useId();
  const [editingId, setEditingId] = useState<string | null>(null);
  const [dismissedFirstRun, setDismissedFirstRun] = useState(false);
  const [addOpen, setAddOpen] = useState(false);
  const [addMode, setAddMode] = useState<AddMode>("catalog");
  const [visitedModes, setVisitedModes] = useState<Set<AddMode>>(() => new Set(["catalog"]));
  const [selectedCatalogId, setSelectedCatalogId] = useState<string>("");
  const [catalogBusy, setCatalogBusy] = useState(false);
  const [customBusy, setCustomBusy] = useState(false);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);
  const [activatingId, setActivatingId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ModelProviderRecord | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteErr, setDeleteErr] = useState<string | null>(null);

  const languageOptions = useMemo<SelectOption[]>(() => {
    const trimmed = language.trim();
    if (!trimmed || DEFAULT_LANGUAGE_OPTIONS.some((opt) => opt.value === trimmed)) {
      return DEFAULT_LANGUAGE_OPTIONS;
    }
    return [
      { value: trimmed, label: `自定义 (${trimmed})`, group: "当前配置" },
      ...DEFAULT_LANGUAGE_OPTIONS,
    ];
  }, [language]);

  const catalogOptions = useMemo<SelectOption[]>(
    () =>
      addableCatalog.map((item) => ({
        value: item.id,
        label: item.display_name,
        description: item.default_base_url,
        meta: item.key_required ? undefined : "免密钥",
      })),
    [addableCatalog],
  );

  const activeCatalogEntry = useMemo(() => {
    if (addableCatalog.length === 0) return null;
    return addableCatalog.find((c) => c.id === selectedCatalogId) ?? addableCatalog[0];
  }, [addableCatalog, selectedCatalogId]);

  const firstRunTarget = useMemo(() => {
    if (anyUsable || dismissedFirstRun || addOpen || editingId) return null;
    if (providers.length === 0) {
      return effectiveCatalog[0] ?? null;
    }
    return null;
  }, [anyUsable, dismissedFirstRun, addOpen, editingId, providers.length, effectiveCatalog]);

  const switchLocked = catalogBusy || customBusy;
  const effectiveMode: AddMode =
    addableCatalog.length === 0 ? "custom" : addMode;

  const openAddCard = () => {
    const initial: AddMode = addableCatalog.length > 0 ? "catalog" : "custom";
    setEditingId(null);
    setSavedNotice(null);
    setAddMode(initial);
    setVisitedModes(new Set([initial]));
    if (addableCatalog.length > 0) {
      setSelectedCatalogId(addableCatalog[0].id);
    }
    setAddOpen(true);
  };

  const closeAddCard = () => {
    setAddOpen(false);
    setCatalogBusy(false);
    setCustomBusy(false);
  };

  const handleSaveProvider = async (
    providerId: string,
    displayLabel: string,
    payload: ProviderUpsertPayload,
  ) => {
    await onUpsertProvider(providerId, payload);
    setEditingId(null);
    closeAddCard();
    setDismissedFirstRun(true);
    setSavedNotice(`已保存 ${displayLabel}。`);
  };

  const handleActivate = async (row: ModelProviderRecord) => {
    setActivatingId(row.id);
    setSavedNotice(null);
    try {
      await onActivateProvider(row.id, row.active_model || row.models[0]?.id);
      setSavedNotice(`已切换当前使用模型为 ${row.display_name}。`);
    } finally {
      setActivatingId(null);
    }
  };

  const handleConfirmDelete = async () => {
    if (!deleteTarget || deleting) return;
    setDeleting(true);
    setDeleteErr(null);
    try {
      await onDeleteProvider(deleteTarget.id);
      if (editingId === deleteTarget.id) setEditingId(null);
      setSavedNotice(`已移除 ${deleteTarget.display_name}。`);
      setDeleteTarget(null);
    } catch (err) {
      setDeleteErr(err instanceof Error ? err.message : "删除提供商失败");
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="max-w-[760px] space-y-6">
      {/* Quiet DeepSeek-Harness Section Header */}
      <div className="space-y-1">
        <h2 className="text-base font-medium tracking-[-0.01em] text-[var(--text-primary)]">
          模型
        </h2>
        <p className="text-sm text-[var(--text-muted)]">
          填入各提供商的 API 密钥即可使用其模型；API Key 保存在本地仅当前用户可读 (0600)，接口永不回传明文。
        </p>
      </div>

      {savedNotice && (
        <p
          role="status"
          aria-live="polite"
          className="text-xs font-medium text-[var(--status-repaired)]"
        >
          {savedNotice}
        </p>
      )}

      {/* First-Run Instant Setup Posture (Zero providers configured yet) */}
      {firstRunTarget && (
        <div
          data-testid="first-run-provider-setup"
          className="rounded-[18px] border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3.5 shadow-[var(--shadow-xs)]"
        >
          <div className="mb-3 flex items-center justify-between gap-2 px-1">
            <div>
              <div className="text-sm font-medium text-[var(--text-primary)]">
                快速配置首个模型提供商 · {firstRunTarget.display_name}
              </div>
              <p className="text-xs text-[var(--text-muted)]">
                填写 API 密钥即可开始编译与问答，或点击下方“添加模型提供商”切换其他厂商 / 自定义 API。
              </p>
            </div>
          </div>
          <ProviderEditorCard
            key={`firstrun-${firstRunTarget.id}`}
            providerId={firstRunTarget.id}
            displayName={firstRunTarget.display_name}
            declared={false}
            hideTitle
            initialProtocol={firstRunTarget.api_protocol}
            initialBaseUrl={firstRunTarget.default_base_url}
            defaultBaseUrl={firstRunTarget.default_base_url}
            keyRequired={firstRunTarget.key_required}
            hasSavedKey={false}
            initialModels={firstRunTarget.default_models}
            defaultCatalogModels={firstRunTarget.default_models}
            initialActiveModel={firstRunTarget.default_models[0]?.id ?? ""}
            activeKb={activeKb}
            submitLabel="保存并启用"
            onSave={(pid, payload) =>
              handleSaveProvider(pid, firstRunTarget.display_name, payload)
            }
            onCancel={() => setDismissedFirstRun(true)}
          />
        </div>
      )}

      {/* Configured Provider Roster (One Editor Card Open at a Time) */}
      {providers.length > 0 && (
        <ul className="space-y-3" aria-label="已配置的模型提供商">
          {providers.map((row) => {
            const isEditing = !addOpen && editingId === row.id;
            const catalogSpec = catalogById.get(row.id);
            const dotConfigured = !row.key_required || row.has_api_key;

            return (
              <li
                key={row.id}
                className="rounded-[18px] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 py-3.5 shadow-[var(--shadow-xs)] transition-colors"
              >
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="truncate text-sm font-medium text-[var(--text-primary)]">
                      {row.display_name}
                    </span>

                    {row.declared && (
                      <span className="shrink-0 rounded-[4px] border border-[var(--border-subtle)] px-1.5 py-0.5 text-[11px] leading-none font-normal text-[var(--text-secondary)]">
                        自定义
                      </span>
                    )}

                    <span
                      role="img"
                      aria-label={dotConfigured ? "API 密钥已配置" : "API 密钥缺失"}
                      title={dotConfigured ? "API 密钥已配置" : "API 密钥缺失"}
                      className={`inline-block h-2 w-2 shrink-0 rounded-full ${
                        dotConfigured
                          ? "bg-[var(--status-repaired)]"
                          : "bg-[var(--status-error)]"
                      }`}
                    />

                    {row.is_active && (
                      <Badge tone="accent" icon={<Check className="h-3 w-3" aria-hidden="true" />}>
                        使用中{row.active_model ? ` · ${row.active_model}` : ""}
                      </Badge>
                    )}

                    {!row.is_active && row.active_model && (
                      <span className="hidden truncate font-mono text-xs text-[var(--text-muted)] sm:inline">
                        {row.active_model}
                      </span>
                    )}
                  </div>

                  <div className="flex shrink-0 items-center gap-1.5">
                    {!row.is_active && (
                      <button
                        type="button"
                        disabled={activatingId === row.id}
                        onClick={() => void handleActivate(row)}
                        className="inline-flex h-7 cursor-pointer items-center rounded-[8px] px-2.5 text-xs font-medium text-[var(--accent-text-soft)] transition-colors hover:bg-[var(--accent-soft)] disabled:opacity-40"
                      >
                        {activatingId === row.id ? "切换中…" : "设为当前"}
                      </button>
                    )}
                    <button
                      type="button"
                      aria-label={`编辑 ${row.display_name}`}
                      onClick={() => {
                        setSavedNotice(null);
                        setAddOpen(false);
                        setEditingId(isEditing ? null : row.id);
                      }}
                      className="inline-flex h-7 cursor-pointer items-center rounded-[8px] border border-[var(--border-subtle)] bg-transparent px-2.5 text-xs font-medium text-[var(--text-primary)] transition-colors hover:bg-[var(--bg-hover)]"
                    >
                      {isEditing ? "收起" : "编辑"}
                    </button>
                    {row.removable && (
                      <button
                        type="button"
                        aria-label={`删除 ${row.display_name}`}
                        onClick={() => {
                          setDeleteErr(null);
                          setDeleteTarget(row);
                        }}
                        className="inline-flex h-7 cursor-pointer items-center rounded-[8px] px-2.5 text-xs font-medium text-[var(--status-error)] transition-colors hover:bg-[var(--status-error-soft)]"
                      >
                        删除
                      </button>
                    )}
                  </div>
                </div>

                {/* Subtitle metadata when collapsed */}
                {!isEditing && (
                  <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-[var(--text-muted)]">
                    <span>{getProtocolLabel(row.api_protocol)}</span>
                    {row.base_url && <span className="truncate font-mono">{row.base_url}</span>}
                    <span>{row.models.length} 个模型</span>
                  </div>
                )}

                {isEditing && (
                  <div className="mt-3.5">
                    <ProviderEditorCard
                      key={`edit-${row.id}`}
                      providerId={row.id}
                      displayName={row.display_name}
                      declared={row.declared}
                      hideTitle
                      initialProtocol={row.api_protocol}
                      initialBaseUrl={row.base_url}
                      defaultBaseUrl={row.default_base_url ?? catalogSpec?.default_base_url}
                      keyRequired={row.key_required}
                      hasSavedKey={row.has_api_key}
                      maskedSavedKey={row.masked_api_key}
                      initialModels={row.models}
                      defaultCatalogModels={catalogSpec?.default_models}
                      initialActiveModel={row.active_model}
                      activeKb={activeKb}
                      onSave={(pid, payload) =>
                        handleSaveProvider(pid, payload.display_name || row.display_name, payload)
                      }
                      onCancel={() => setEditingId(null)}
                    />
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {/* Unified Add Provider Entry: Full-Width Dashed Slot -> 2-Mode Sliding Segmented Card */}
      <div>
        {addOpen ? (
          <div
            data-testid="add-provider-card"
            className="space-y-4 rounded-[18px] border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 shadow-[var(--shadow-xs)]"
          >
            <div className="flex flex-col items-start gap-2">
              <SegmentedControl<AddMode>
                id={addId}
                label="添加方式"
                value={effectiveMode}
                disabled={switchLocked}
                options={[
                  {
                    value: "catalog",
                    label: "第三方模型提供商",
                    disabled: addableCatalog.length === 0,
                    title: addableCatalog.length === 0 ? "内置目录中的提供商都已添加。" : undefined,
                  },
                  {
                    value: "custom",
                    label: "自定义模型 API",
                  },
                ]}
                onChange={(next) => {
                  setAddMode(next);
                  setVisitedModes((prev) => new Set([...prev, next]));
                }}
              />
              <p className="text-xs leading-relaxed text-[var(--text-muted)]">
                {effectiveMode === "catalog"
                  ? "从内置目录中选择 DeepSeek、OpenAI、Anthropic、通义千问、Kimi 或本地 Ollama，填入 API 密钥即可使用。"
                  : "连接中转站、企业私有网关、自部署服务或其他兼容 OpenAI / Anthropic / Gemini 协议的接口，需填写 API 地址、协议和模型。"}
              </p>
            </div>

            {/* Catalog Panel (kept mounted while open so switching modes preserves drafts) */}
            {(effectiveMode === "catalog" || visitedModes.has("catalog")) && activeCatalogEntry && (
              <div
                id={`${addId}-catalog-panel`}
                role="tabpanel"
                aria-labelledby={`${addId}-catalog`}
                hidden={effectiveMode !== "catalog"}
                className="space-y-3.5"
              >
                <div className="space-y-1.5">
                  <span className="block text-xs font-medium text-[var(--text-secondary)]">
                    提供商
                  </span>
                  <Select
                    data-testid="catalog-provider-select"
                    value={activeCatalogEntry.id}
                    onValueChange={setSelectedCatalogId}
                    options={catalogOptions}
                    ariaLabel="选择模型提供商"
                    disabled={catalogBusy}
                  />
                </div>

                <div className="rounded-[14px] border border-[var(--border-divider)] bg-[var(--bg-surface)]/55">
                  <ProviderEditorCard
                    key={`add-catalog-${activeCatalogEntry.id}`}
                    providerId={activeCatalogEntry.id}
                    displayName={activeCatalogEntry.display_name}
                    declared={false}
                    hideTitle
                    initialProtocol={activeCatalogEntry.api_protocol}
                    initialBaseUrl={activeCatalogEntry.default_base_url}
                    defaultBaseUrl={activeCatalogEntry.default_base_url}
                    keyRequired={activeCatalogEntry.key_required}
                    hasSavedKey={false}
                    initialModels={activeCatalogEntry.default_models}
                    defaultCatalogModels={activeCatalogEntry.default_models}
                    initialActiveModel={activeCatalogEntry.default_models[0]?.id ?? ""}
                    activeKb={activeKb}
                    submitLabel="保存并启用"
                    onSave={(pid, payload) =>
                      handleSaveProvider(pid, activeCatalogEntry.display_name, payload)
                    }
                    onCancel={closeAddCard}
                    onBusyChange={setCatalogBusy}
                  />
                </div>
              </div>
            )}

            {/* Custom Model API Panel (kept mounted while open so drafts survive switches) */}
            {(effectiveMode === "custom" || visitedModes.has("custom")) && (
              <div
                id={`${addId}-custom-panel`}
                role="tabpanel"
                aria-labelledby={`${addId}-custom`}
                hidden={effectiveMode !== "custom"}
              >
                <CustomProviderCard
                  takenIds={providers.map((p) => p.id)}
                  activeKb={activeKb}
                  onCreate={(pid, payload) =>
                    handleSaveProvider(pid, payload.display_name || pid, payload)
                  }
                  onCancel={closeAddCard}
                  onBusyChange={setCustomBusy}
                />
              </div>
            )}
          </div>
        ) : (
          <button
            type="button"
            data-testid="add-provider-button"
            onClick={openAddCard}
            className="flex h-11 w-full cursor-pointer items-center justify-center gap-1.5 rounded-[16px] border border-dashed border-[var(--border-strong)] bg-transparent text-sm font-medium text-[var(--text-primary)] transition-colors hover:border-[var(--accent-border)] hover:bg-[var(--bg-hover)]"
          >
            <Plus className="h-4 w-4 text-[var(--text-secondary)]" aria-hidden="true" />
            <span>添加模型提供商</span>
          </button>
        )}
      </div>

      {/* Compact Wiki Compilation Output Language Row */}
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-[18px] border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 py-3.5 shadow-[var(--shadow-xs)]">
        <div className="min-w-0">
          <label
            id="cfg-lang-label"
            htmlFor="cfg-lang"
            className="block text-sm font-medium text-[var(--text-primary)]"
          >
            知识库编译输出语言
          </label>
          <p className="mt-0.5 text-xs text-[var(--text-muted)]">
            控制 Wiki 词条、摘要与问答的默认输出语言，切换后立即生效。
          </p>
        </div>
        <div className="w-56 shrink-0">
          <Select
            id="cfg-lang"
            data-testid="settings-language-select"
            ariaLabelledBy="cfg-lang-label"
            leadingIcon={<Languages className="h-4 w-4" />}
            value={language}
            onValueChange={onLanguageChange}
            options={languageOptions}
          />
        </div>
      </div>

      {/* Delete Provider Confirmation Modal */}
      <Modal
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open && !deleting) setDeleteTarget(null);
        }}
        title={deleteTarget ? `删除 ${deleteTarget.display_name}？` : ""}
        description={
          deleteTarget?.has_api_key
            ? `删除 ${deleteTarget.display_name} 会移除其配置和存储的 API 密钥。`
            : `删除 ${deleteTarget?.display_name ?? ""} 会移除其配置。`
        }
        size="sm"
      >
        <div className="space-y-4">
          {deleteErr && (
            <p role="alert" className="text-xs text-[var(--status-error)]">
              {deleteErr}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button
              variant="ghost"
              size="sm"
              disabled={deleting}
              onClick={() => setDeleteTarget(null)}
            >
              取消
            </Button>
            <Button
              variant="danger"
              size="sm"
              loading={deleting}
              onClick={() => void handleConfirmDelete()}
            >
              {deleting ? "正在删除…" : `删除 ${deleteTarget?.display_name ?? ""}`}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
};
