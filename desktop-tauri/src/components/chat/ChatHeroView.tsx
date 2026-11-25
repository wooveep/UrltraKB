import React from "react";
import { BookOpen, FileText, Sparkles, UploadCloud } from "lucide-react";
import type { DocumentItem, ValidationMode } from "../../api/types";
import type { ModelProviderRecord } from "../../api/providerTypes";
import type { ChatFocusContext, LibraryTab } from "../../store/useAppStore";
import type { FriendlyErrorInfo, RecoveryActionKind } from "../../utils/friendlyErrors";
import { SUGGESTION_CARDS } from "../../pages/chatConstants";
import { ChatComposer } from "../ChatComposer";
import { ColdStartGuideCard } from "../ColdStartGuideCard";
import { TurnErrorRow } from "./TurnErrorRow";

export interface ChatHeroViewProps {
  activeKb: string;
  documents: DocumentItem[];
  conceptCount: number;
  showColdStartGuide: boolean;
  hasApiKey: boolean;
  sessionError: FriendlyErrorInfo | null;
  recovering: boolean;
  input: string;
  streaming: boolean;
  chatFocusContext: ChatFocusContext | null;
  validationMode: ValidationMode;
  providers: ModelProviderRecord[];
  activeProviderId?: string | null;
  activeModelId?: string | null;
  effectiveModel: string;
  onChangeInput: (val: string) => void;
  onSubmitPrompt: (prompt: string) => void;
  onStop: () => void;
  onChangeFocusContext: (ctx: ChatFocusContext | null) => void;
  onToggleValidationMode: (mode: ValidationMode) => void;
  onOpenQuickImport: () => void;
  onSelectModel: (providerId: string, modelId: string) => void;
  onOpenModelSettings: () => void;
  onOpenLibrarySpace: (tab: LibraryTab) => void;
  onColdStartSelectKb: () => void;
  onRecoveryAction: (action: RecoveryActionKind) => void;
}

export const ChatHeroView: React.FC<ChatHeroViewProps> = ({
  activeKb,
  documents,
  conceptCount,
  showColdStartGuide,
  hasApiKey,
  sessionError,
  recovering,
  input,
  streaming,
  chatFocusContext,
  validationMode,
  providers,
  activeProviderId,
  activeModelId,
  effectiveModel,
  onChangeInput,
  onSubmitPrompt,
  onStop,
  onChangeFocusContext,
  onToggleValidationMode,
  onOpenQuickImport,
  onSelectModel,
  onOpenModelSettings,
  onOpenLibrarySpace,
  onColdStartSelectKb,
  onRecoveryAction,
}) => {
  return (
    <div className="ukb-hero-backdrop flex flex-1 flex-col items-center justify-center overflow-y-auto px-6 pb-12">
      <div className="w-full max-w-[760px] space-y-7">
        <div className="flex flex-col items-center text-center">
          <div className="ukb-hero-orb flex h-14 w-14 items-center justify-center rounded-[18px]">
            <Sparkles className="h-6 w-6 stroke-[1.75]" aria-hidden="true" />
          </div>
          <h1 className="mt-5 text-[1.625rem] font-semibold tracking-[-0.015em] text-[var(--text-primary)] sm:text-[1.75rem] [text-wrap:balance]">
            问点什么，或直接拖入文档构建知识库
          </h1>
          <p className="mt-2.5 max-w-xl text-sm font-normal leading-relaxed text-[var(--text-secondary)] [text-wrap:pretty]">
            基于 PageIndex 树索引与互联 Wiki 进行无向量精准推理，每一条结论均可一键核验原文出处。
          </p>

          {activeKb && (
            <div className="mt-5 flex flex-wrap items-center justify-center gap-2.5">
              <button
                type="button"
                onClick={() => onOpenLibrarySpace("import")}
                className="ukb-btn ukb-btn-secondary ukb-interactive inline-flex min-h-9 cursor-pointer items-center gap-1.5 rounded-full px-4 py-1.5 text-sm font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                <FileText className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
                <span className="tabular-nums">已索引 {documents.length} 篇资料</span>
              </button>
              <button
                type="button"
                onClick={() => onOpenLibrarySpace("wiki")}
                className="ukb-btn ukb-btn-secondary ukb-interactive inline-flex min-h-9 cursor-pointer items-center gap-1.5 rounded-full px-4 py-1.5 text-sm font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                <BookOpen className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />
                <span className="tabular-nums">{conceptCount} 个 Wiki 页面</span>
              </button>
              <button
                type="button"
                onClick={onOpenQuickImport}
                className="ukb-btn ukb-btn-subtle ukb-interactive inline-flex min-h-9 cursor-pointer items-center gap-1.5 rounded-full px-4 py-1.5 text-sm font-medium"
              >
                <UploadCloud className="h-4 w-4" aria-hidden="true" />
                <span>零拷贝导入资料</span>
              </button>
            </div>
          )}
        </div>

        {showColdStartGuide && (
          <ColdStartGuideCard
            hasActiveKb={Boolean(activeKb)}
            activeKb={activeKb}
            hasModelKey={hasApiKey}
            onSelectOrCreateKb={onColdStartSelectKb}
            onConfigureModel={onOpenModelSettings}
          />
        )}

        {sessionError && (
          <TurnErrorRow
            error={sessionError}
            recovering={recovering}
            onAction={onRecoveryAction}
          />
        )}

        <ChatComposer
          hero
          value={input}
          onChange={onChangeInput}
          onSubmit={() => onSubmitPrompt(input)}
          onStop={onStop}
          streaming={streaming}
          disabled={!activeKb}
          activeKb={activeKb}
          documents={documents}
          focusContext={chatFocusContext}
          onChangeFocusContext={onChangeFocusContext}
          validationMode={validationMode}
          onToggleValidationMode={onToggleValidationMode}
          onOpenQuickImport={onOpenQuickImport}
          providers={providers}
          activeProviderId={activeProviderId}
          activeModelId={activeModelId}
          effectiveModel={effectiveModel}
          onSelectModel={onSelectModel}
          onOpenModelSettings={onOpenModelSettings}
        />

        {!showColdStartGuide && (
          <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-3">
            {SUGGESTION_CARDS.map((card) => {
              const Icon = card.icon;
              return (
                <button
                  key={card.title}
                  type="button"
                  disabled={!activeKb}
                  onClick={() => onSubmitPrompt(card.prompt)}
                  className="ukb-card-interactive ukb-surface-transition group flex cursor-pointer flex-col items-start rounded-2xl p-4.5 text-left disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <span className="ukb-interactive flex h-9 w-9 items-center justify-center rounded-xl bg-[var(--bg-elevated)] text-[var(--accent-text-soft)] group-hover:bg-[var(--accent-soft)] group-hover:text-[var(--accent)]">
                    <Icon className="h-4 w-4" aria-hidden="true" />
                  </span>
                  <div className="mt-3 text-[0.9375rem] font-semibold tracking-[-0.01em] text-[var(--text-primary)]">
                    {card.title}
                  </div>
                  <p className="mt-1.5 text-[0.8125rem] font-normal leading-normal text-[var(--text-muted)]">
                    {card.subtitle}
                  </p>
                </button>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
