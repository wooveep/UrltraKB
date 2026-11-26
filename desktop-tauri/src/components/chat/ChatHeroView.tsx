import React from "react";
import { ArrowRight, BookOpen, FileText, UploadCloud } from "lucide-react";
import type { AnswerStyle, DocumentItem, ValidationMode } from "../../api/types";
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
  answerStyle: AnswerStyle;
  providers: ModelProviderRecord[];
  activeProviderId?: string | null;
  activeModelId?: string | null;
  effectiveModel: string;
  onChangeInput: (val: string) => void;
  onSubmitPrompt: (prompt: string) => void;
  onStop: () => void;
  onChangeFocusContext: (ctx: ChatFocusContext | null) => void;
  onToggleValidationMode: (mode: ValidationMode) => void;
  onChangeAnswerStyle: (style: AnswerStyle) => void;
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
  answerStyle,
  providers,
  activeProviderId,
  activeModelId,
  effectiveModel,
  onChangeInput,
  onSubmitPrompt,
  onStop,
  onChangeFocusContext,
  onToggleValidationMode,
  onChangeAnswerStyle,
  onOpenQuickImport,
  onSelectModel,
  onOpenModelSettings,
  onOpenLibrarySpace,
  onColdStartSelectKb,
  onRecoveryAction,
}) => {
  return (
    <div className="flex flex-1 flex-col items-center justify-center overflow-y-auto px-6 pb-12 pt-6">
      <div className="w-full max-w-[740px] space-y-6">
        <div className="space-y-2.5 text-left">
          {activeKb && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[0.8125rem] text-[var(--text-muted)]">
              <span className="font-mono text-xs font-medium text-[var(--text-secondary)]">
                {activeKb}
              </span>
              <span aria-hidden="true" className="text-[var(--border-strong)]">
                /
              </span>
              <button
                type="button"
                onClick={() => onOpenLibrarySpace("import")}
                className="inline-flex cursor-pointer items-center gap-1 text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:underline underline-offset-4"
              >
                <FileText className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="tabular-nums">已索引 {documents.length} 篇资料</span>
              </button>
              <span aria-hidden="true" className="text-[var(--border-strong)]">
                ·
              </span>
              <button
                type="button"
                onClick={() => onOpenLibrarySpace("wiki")}
                className="inline-flex cursor-pointer items-center gap-1 text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:underline underline-offset-4"
              >
                <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="tabular-nums">{conceptCount} 个 Wiki 页面</span>
              </button>
              <span aria-hidden="true" className="text-[var(--border-strong)]">
                ·
              </span>
              <button
                type="button"
                onClick={onOpenQuickImport}
                className="inline-flex cursor-pointer items-center gap-1 font-medium text-[var(--accent-text-soft)] hover:text-[var(--accent)] hover:underline underline-offset-4"
              >
                <UploadCloud className="h-3.5 w-3.5" aria-hidden="true" />
                <span>导入资料</span>
              </button>
            </div>
          )}

          <h1 className="text-[1.5rem] font-semibold tracking-[-0.025em] text-[var(--text-primary)] sm:text-[1.6875rem] [text-wrap:balance]">
            问点什么，或直接拖入文档构建知识库
          </h1>
          <p className="max-w-2xl text-sm font-normal leading-relaxed text-[var(--text-muted)] [text-wrap:pretty]">
            基于 PageIndex 树索引与互联 Wiki 检索原文证据，每条引用均可定位回读。
          </p>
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
          answerStyle={answerStyle}
          onChangeAnswerStyle={onChangeAnswerStyle}
          onOpenQuickImport={onOpenQuickImport}
          providers={providers}
          activeProviderId={activeProviderId}
          activeModelId={activeModelId}
          effectiveModel={effectiveModel}
          onSelectModel={onSelectModel}
          onOpenModelSettings={onOpenModelSettings}
        />

        {!showColdStartGuide && (
          <div className="divide-y divide-[var(--border-divider)] overflow-hidden rounded-[10px] border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
            {SUGGESTION_CARDS.map((card) => {
              const Icon = card.icon;
              return (
                <button
                  key={card.title}
                  type="button"
                  disabled={!activeKb}
                  onClick={() => onSubmitPrompt(card.prompt)}
                  className="ukb-interactive group flex w-full cursor-pointer items-center justify-between gap-4 px-4 py-3 text-left hover:bg-[var(--bg-elevated)]/70 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <div className="flex min-w-0 items-center gap-3">
                    <Icon
                      className="h-4 w-4 shrink-0 text-[var(--text-muted)] group-hover:text-[var(--text-primary)]"
                      aria-hidden="true"
                    />
                    <div className="flex min-w-0 flex-col gap-0.5 sm:flex-row sm:items-baseline sm:gap-2.5">
                      <span className="shrink-0 text-sm font-medium text-[var(--text-primary)]">
                        {card.title}
                      </span>
                      <span className="truncate text-[0.8125rem] text-[var(--text-muted)]">
                        {card.subtitle}
                      </span>
                    </div>
                  </div>
                  <ArrowRight
                    className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)] opacity-0 transition-opacity group-hover:opacity-100"
                    aria-hidden="true"
                  />
                </button>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
