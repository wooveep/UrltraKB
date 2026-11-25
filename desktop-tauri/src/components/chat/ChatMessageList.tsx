import React from "react";
import { Check, Clock, Copy } from "lucide-react";
import type { ChatTraceStep, CitationReference } from "../../api/types";
import { OUTCOME_LABELS } from "../../pages/chatConstants";
import type { FriendlyErrorInfo, RecoveryActionKind } from "../../utils/friendlyErrors";
import { MarkdownRenderer } from "../MarkdownRenderer";
import { RunningStatusBar } from "./RunningStatusBar";
import { TurnErrorRow } from "./TurnErrorRow";
import { TurnProcessDisclosure } from "./TurnProcessDisclosure";
import { TurnTailActions } from "./TurnTailActions";

export interface ChatMessageItem {
  id: string;
  role: "user" | "assistant";
  content: string;
  traces?: ChatTraceStep[];
  outcome?: string | null;
  citations?: CitationReference[];
  error?: FriendlyErrorInfo | null;
  queuedNotice?: string | null;
  stopped?: boolean;
  durationMs?: number | null;
  promptForRegen?: string;
}

export interface ActiveRunState {
  assistantId: string;
  stage: string;
  activeToolName: string | null;
  startedAt: number;
  lastActivityAt: number;
}

export interface ChatMessageListProps {
  messages: ChatMessageItem[];
  activeRun: ActiveRunState | null;
  lastAssistantId: string | null;
  activeKb: string;
  apiBaseUrl?: string;
  copiedId: string | null;
  recovering: boolean;
  sessionError: FriendlyErrorInfo | null;
  scrollerRef: React.RefObject<HTMLDivElement | null>;
  messageRefs: React.MutableRefObject<Record<string, HTMLElement | null>>;
  onScroll: () => void;
  onCopy: (msg: ChatMessageItem) => void;
  onRegenerate: (prompt: string) => void;
  onVerifyCitations: (msg: ChatMessageItem, citationNum?: number) => void;
  onWikilinkClick: (target: string) => void;
  onOpenSettings: () => void;
  onRecoveryAction: (action: RecoveryActionKind, retryPrompt?: string) => void;
}

/**
 * DeepSeek-Harness-inspired editorial conversation stream:
 * full-bleed scroller, centered 760px reading column, right-aligned soft user pills,
 * boxless editorial assistant prose with collapsible retrieval process, live running bar,
 * inline error rows, and compact turn-tail icon actions.
 */
export const ChatMessageList: React.FC<ChatMessageListProps> = ({
  messages,
  activeRun,
  lastAssistantId,
  activeKb,
  apiBaseUrl,
  copiedId,
  recovering,
  sessionError,
  scrollerRef,
  messageRefs,
  onScroll,
  onCopy,
  onRegenerate,
  onVerifyCitations,
  onWikilinkClick,
  onOpenSettings,
  onRecoveryAction,
}) => {
  const streaming = activeRun !== null;

  return (
    <div
      ref={scrollerRef}
      onScroll={onScroll}
      className="relative flex-1 overflow-y-auto px-6 pb-8 pt-3"
    >
      <div className="mx-auto max-w-[760px] space-y-7">
        {messages.map((msg) => {
          const isRunningThisTurn = activeRun?.assistantId === msg.id;
          const outcomeMeta = msg.outcome ? OUTCOME_LABELS[msg.outcome] : null;
          const citationCount = msg.citations?.length ?? 0;
          const isLatestAssistant = msg.id === lastAssistantId;

          if (msg.role === "user") {
            return (
              <div
                key={msg.id}
                ref={(el) => {
                  messageRefs.current[msg.id] = el;
                }}
                className="group flex flex-col items-end"
              >
                <div className="max-w-[min(78%,560px)] rounded-[10px] border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-4 py-2.5 text-[0.9375rem] font-normal leading-relaxed text-[var(--text-primary)]">
                  <div className="whitespace-pre-wrap">{msg.content}</div>
                </div>
                <div className="ukb-hover-actions mt-1 flex items-center gap-1 pr-0.5">
                  <button
                    type="button"
                    onClick={() => onCopy(msg)}
                    aria-label="复制提问"
                    title="复制提问"
                    className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-md text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                  >
                    {copiedId === msg.id ? (
                      <Check
                        className="h-3.5 w-3.5 text-[var(--status-repaired)]"
                        aria-hidden="true"
                      />
                    ) : (
                      <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                  </button>
                </div>
              </div>
            );
          }

          return (
            <article
              key={msg.id}
              ref={(el) => {
                messageRefs.current[msg.id] = el;
              }}
              className="group w-full"
            >
              <TurnProcessDisclosure
                traces={msg.traces ?? []}
                streaming={isRunningThisTurn}
                durationMs={msg.durationMs}
              />

              {msg.content && (
                <MarkdownRenderer
                  content={msg.content}
                  kb={activeKb}
                  apiBaseUrl={apiBaseUrl}
                  enableCitations
                  onWikilinkClick={onWikilinkClick}
                  onCitationClick={(num) => onVerifyCitations(msg, num)}
                />
              )}

              {isRunningThisTurn && activeRun && (
                <RunningStatusBar
                  stage={activeRun.stage}
                  activeToolName={activeRun.activeToolName}
                  startedAt={activeRun.startedAt}
                  lastActivityAt={activeRun.lastActivityAt}
                  onOpenSettings={onOpenSettings}
                />
              )}

              {!isRunningThisTurn && msg.stopped && (
                <div className="mt-2.5 flex items-center gap-2 border-t border-[var(--border-divider)] pt-2.5 text-xs text-[var(--text-muted)]">
                  <span>已手动停止生成</span>
                  {msg.promptForRegen && (
                    <button
                      type="button"
                      onClick={() => onRegenerate(msg.promptForRegen!)}
                      className="cursor-pointer font-medium text-[var(--accent)] hover:underline"
                    >
                      重新生成
                    </button>
                  )}
                </div>
              )}

              {!isRunningThisTurn && msg.queuedNotice && (
                <div className="mt-2 flex items-center gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-[0.8125rem] text-[var(--text-secondary)]">
                  <Clock className="h-4 w-4 shrink-0 text-[var(--accent)]" aria-hidden="true" />
                  <span>{msg.queuedNotice}</span>
                </div>
              )}

              {!isRunningThisTurn && msg.error && (
                <TurnErrorRow
                  error={msg.error}
                  recovering={recovering}
                  onAction={(act) => onRecoveryAction(act, msg.promptForRegen)}
                />
              )}

              {!isRunningThisTurn && msg.content && (
                <TurnTailActions
                  copied={copiedId === msg.id}
                  citationCount={citationCount}
                  outcomeLabel={outcomeMeta?.label ?? null}
                  outcomeTone={outcomeMeta?.tone}
                  durationMs={msg.durationMs}
                  isLatest={isLatestAssistant}
                  canRegenerate={Boolean(msg.promptForRegen) && !streaming}
                  onCopy={() => onCopy(msg)}
                  onRegenerate={() => {
                    if (msg.promptForRegen) onRegenerate(msg.promptForRegen);
                  }}
                  onVerifyCitations={() => onVerifyCitations(msg)}
                />
              )}
            </article>
          );
        })}

        {sessionError && (
          <TurnErrorRow
            error={sessionError}
            recovering={recovering}
            onAction={(act) => onRecoveryAction(act)}
          />
        )}
      </div>
    </div>
  );
};
