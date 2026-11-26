import React, { useEffect, useRef, useState } from "react";
import {
  ArrowUp,
  Check,
  ChevronDown,
  FileText,
  MessageSquareText,
  Paperclip,
  ShieldAlert,
  ShieldCheck,
  Square,
  Target,
  X,
} from "lucide-react";
import type { AnswerStyle, DocumentItem, ValidationMode } from "../api/types";
import type { ModelProviderRecord } from "../api/providerTypes";
import type { ChatFocusContext } from "../store/useAppStore";
import { ComposerModelPicker } from "./ComposerModelPicker";

const ANSWER_STYLE_OPTIONS: Array<{
  value: AnswerStyle;
  label: string;
  shortLabel: string;
  hint: string;
}> = [
  {
    value: "natural",
    label: "自然顾问（推荐）",
    shortLabel: "自然顾问",
    hint: "直奔问题本身，表达流畅专业，不堆砌文档盘点套话",
  },
  {
    value: "concise",
    label: "精炼直给",
    shortLabel: "精炼直给",
    hint: "1–3 段结论与关键参数，省去背景铺垫",
  },
  {
    value: "audit",
    label: "严谨审计",
    shortLabel: "严谨审计",
    hint: "逐条绑定页码、条件、规范强度与信息边界",
  },
];

export interface ChatComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onStop?: () => void;
  streaming: boolean;
  disabled: boolean;
  activeKb: string;
  documents: DocumentItem[];
  focusContext: ChatFocusContext | null;
  onChangeFocusContext: (ctx: ChatFocusContext | null) => void;
  validationMode: ValidationMode;
  onToggleValidationMode: (mode: ValidationMode) => void;
  answerStyle?: AnswerStyle;
  onChangeAnswerStyle?: (style: AnswerStyle) => void;
  onOpenQuickImport: () => void;
  providers?: ModelProviderRecord[];
  activeProviderId?: string | null;
  activeModelId?: string | null;
  effectiveModel?: string | null;
  onSelectModel?: (providerId: string, modelId: string) => void;
  onOpenModelSettings?: () => void;
  hero?: boolean;
}

export const ChatComposer: React.FC<ChatComposerProps> = ({
  value,
  onChange,
  onSubmit,
  onStop,
  streaming,
  disabled,
  activeKb,
  documents,
  focusContext,
  onChangeFocusContext,
  validationMode,
  onToggleValidationMode,
  answerStyle = "natural",
  onChangeAnswerStyle,
  onOpenQuickImport,
  providers = [],
  activeProviderId,
  activeModelId,
  effectiveModel,
  onSelectModel,
  onOpenModelSettings,
  hero = false,
}) => {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const pickerRef = useRef<HTMLDivElement | null>(null);
  const stylePickerRef = useRef<HTMLDivElement | null>(null);
  const [docPickerOpen, setDocPickerOpen] = useState(false);
  const [stylePickerOpen, setStylePickerOpen] = useState(false);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, hero ? 168 : 140)}px`;
  }, [value, hero]);

  useEffect(() => {
    if (!docPickerOpen && !stylePickerOpen) return;
    const onDown = (e: MouseEvent) => {
      if (
        docPickerOpen &&
        pickerRef.current &&
        e.target instanceof Node &&
        !pickerRef.current.contains(e.target)
      ) {
        setDocPickerOpen(false);
      }
      if (
        stylePickerOpen &&
        stylePickerRef.current &&
        e.target instanceof Node &&
        !stylePickerRef.current.contains(e.target)
      ) {
        setStylePickerOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setDocPickerOpen(false);
        setStylePickerOpen(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [docPickerOpen, stylePickerOpen]);

  const currentStyleMeta =
    ANSWER_STYLE_OPTIONS.find((item) => item.value === answerStyle) ?? ANSWER_STYLE_OPTIONS[0];

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      if (!disabled && !streaming && value.trim()) {
        onSubmit();
      }
    }
  };

  return (
    <div
      className={`ukb-composer-island ukb-surface-transition relative rounded-[12px] ${
        hero ? "p-3.5" : "p-3"
      }`}
    >
      {/* Focused Document / Wiki Context Chip */}
      {focusContext && (
        <div className="mb-2 flex items-center gap-1.5 px-1">
          <span className="inline-flex items-center gap-1.5 rounded-[6px] border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1 text-xs font-medium text-[var(--text-primary)]">
            <Target className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" aria-hidden="true" />
            <span className="max-w-[260px] truncate">聚焦：{focusContext.label}</span>
            <button
              type="button"
              onClick={() => onChangeFocusContext(null)}
              aria-label="取消聚焦上下文"
              className="ml-0.5 inline-flex h-4 w-4 cursor-pointer items-center justify-center rounded-[4px] hover:bg-[var(--bg-hover)]"
            >
              <X className="h-3 w-3" aria-hidden="true" />
            </button>
          </span>
        </div>
      )}

      {/* Multi-line Auto-Sizing Input */}
      <textarea
        ref={textareaRef}
        rows={hero ? 2 : 1}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={handleKeyDown}
        disabled={disabled && !streaming}
        aria-label="输入问题"
        placeholder={
          activeKb
            ? `向「${activeKb}」提问，支持多文档综合推理与溯源核验...`
            : "请先在左侧栏选择或创建一个知识库..."
        }
        className="w-full resize-none bg-transparent px-1.5 py-1 text-[0.9375rem] font-normal leading-relaxed text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none focus-visible:outline-none"
      />

      {/* Bottom Floating Toolbar */}
      <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-divider)] pt-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          {/* Paperclip Quick Import */}
          <button
            type="button"
            onClick={onOpenQuickImport}
            title="添加本地文件、目录或 URL（边导边问）"
            className="ukb-btn ukb-btn-ghost ukb-interactive inline-flex min-h-7.5 cursor-pointer items-center gap-1.5 rounded-[7px] px-2.5 py-1 text-[0.8125rem] font-medium"
          >
            <Paperclip className="h-3.5 w-3.5" aria-hidden="true" />
            <span>添加资料</span>
          </button>

          {/* Focus Document Popover */}
          <div ref={pickerRef} className="relative">
            <button
              type="button"
              onClick={() => setDocPickerOpen((o) => !o)}
              aria-expanded={docPickerOpen}
              aria-haspopup="listbox"
              className={`ukb-btn ukb-interactive inline-flex min-h-7.5 cursor-pointer items-center gap-1.5 rounded-[7px] px-2.5 py-1 text-[0.8125rem] font-medium ${
                focusContext ? "ukb-btn-subtle" : "ukb-btn-ghost"
              }`}
            >
              <Target className="h-3.5 w-3.5" aria-hidden="true" />
              <span>聚焦文档</span>
              <ChevronDown
                className={`h-3.5 w-3.5 text-[var(--text-muted)] transition-transform duration-150 ${
                  docPickerOpen ? "rotate-180" : ""
                }`}
                aria-hidden="true"
              />
            </button>

            {docPickerOpen && (
              <div
                role="listbox"
                data-state="open"
                aria-label="选择聚焦提问的文档"
                className="ukb-popover-surface absolute bottom-11 left-0 z-40 w-80 overflow-hidden rounded-[12px] p-1.5"
              >
                <div className="flex items-center justify-between px-3 py-1.5 text-xs font-medium text-[var(--text-muted)]">
                  <span>选择聚焦文档 ({documents.length})</span>
                  {focusContext && (
                    <button
                      type="button"
                      onClick={() => {
                        onChangeFocusContext(null);
                        setDocPickerOpen(false);
                      }}
                      className="cursor-pointer font-medium text-[var(--accent)] hover:underline"
                    >
                      全部范围
                    </button>
                  )}
                </div>
                <div className="max-h-56 space-y-0.5 overflow-y-auto">
                  {documents.length === 0 ? (
                    <p className="px-3 py-4 text-center text-[0.8125rem] text-[var(--text-muted)]">
                      当前知识库暂无已索引文档
                    </p>
                  ) : (
                    documents.map((doc) => {
                      const active = focusContext?.id === (doc.source_id || doc.hash);
                      return (
                        <button
                          key={doc.hash}
                          type="button"
                          role="option"
                          aria-selected={active}
                          onClick={() => {
                            onChangeFocusContext({
                              id: doc.source_id || doc.hash,
                              label: doc.name,
                              kind: "document",
                            });
                            setDocPickerOpen(false);
                          }}
                          className={`flex min-h-9 w-full cursor-pointer items-center justify-between gap-2 rounded-[8px] px-3 py-1.5 text-left text-sm transition-colors ${
                            active
                              ? "bg-[var(--accent-soft)] font-medium text-[var(--accent-text-soft)]"
                              : "font-normal text-[var(--text-primary)] hover:bg-[var(--accent-soft)]/55"
                          }`}
                        >
                          <span className="flex min-w-0 flex-1 items-center gap-2">
                            <FileText
                              className="h-4 w-4 shrink-0 text-[var(--accent)]"
                              aria-hidden="true"
                            />
                            <span className="min-w-0 flex-1 truncate">{doc.name}</span>
                          </span>
                          <span className="flex shrink-0 items-center gap-2">
                            {doc.pages != null && (
                              <span className="font-mono text-xs font-medium text-[var(--text-muted)] tabular-nums">
                                {doc.pages}页
                              </span>
                            )}
                            {active && (
                              <Check
                                className="h-4 w-4 stroke-[2.2] text-[var(--accent)]"
                                aria-hidden="true"
                              />
                            )}
                          </span>
                        </button>
                      );
                    })
                  )}
                </div>
              </div>
            )}
          </div>

          {/* Answer Style Quick Switch */}
          {onChangeAnswerStyle && (
            <div ref={stylePickerRef} className="relative">
              <button
                type="button"
                onClick={() => setStylePickerOpen((o) => !o)}
                aria-expanded={stylePickerOpen}
                aria-haspopup="listbox"
                aria-label={`回答风格：${currentStyleMeta.shortLabel}`}
                title="切换问答表达风格（不影响原文档防幻觉核验）"
                className={`ukb-btn ukb-interactive inline-flex min-h-7.5 cursor-pointer items-center gap-1.5 rounded-[7px] px-2.5 py-1 text-[0.8125rem] font-medium ${
                  answerStyle !== "natural" ? "ukb-btn-subtle" : "ukb-btn-ghost"
                }`}
              >
                <MessageSquareText className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
                <span>{currentStyleMeta.shortLabel}</span>
                <ChevronDown
                  className={`h-3.5 w-3.5 text-[var(--text-muted)] transition-transform duration-150 ${
                    stylePickerOpen ? "rotate-180" : ""
                  }`}
                  aria-hidden="true"
                />
              </button>

              {stylePickerOpen && (
                <div
                  role="listbox"
                  data-state="open"
                  aria-label="选择回答风格"
                  className="ukb-popover-surface absolute bottom-11 left-0 z-40 w-72 overflow-hidden rounded-[12px] p-1.5"
                >
                  <div className="px-3 py-1.5 text-xs font-medium text-[var(--text-muted)]">
                    回答风格
                  </div>
                  <div className="space-y-0.5">
                    {ANSWER_STYLE_OPTIONS.map((opt) => {
                      const active = opt.value === answerStyle;
                      return (
                        <button
                          key={opt.value}
                          type="button"
                          role="option"
                          aria-selected={active}
                          onClick={() => {
                            onChangeAnswerStyle(opt.value);
                            setStylePickerOpen(false);
                          }}
                          className={`flex w-full cursor-pointer items-start justify-between gap-2 rounded-[8px] px-3 py-2 text-left transition-colors ${
                            active
                              ? "bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                              : "text-[var(--text-primary)] hover:bg-[var(--accent-soft)]/55"
                          }`}
                        >
                          <div className="min-w-0 flex-1">
                            <div className="text-sm font-medium">{opt.label}</div>
                            <div className="mt-0.5 text-xs font-normal text-[var(--text-muted)]">
                              {opt.hint}
                            </div>
                          </div>
                          {active && (
                            <Check
                              className="mt-0.5 h-4 w-4 shrink-0 stroke-[2.2] text-[var(--accent)]"
                              aria-hidden="true"
                            />
                          )}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Validation Mode Quick Switch */}
          <button
            type="button"
            onClick={() =>
              onToggleValidationMode(validationMode === "lenient" ? "strict" : "lenient")
            }
            title="快速切换导入与编译校验策略"
            className="ukb-btn ukb-btn-ghost ukb-interactive inline-flex min-h-7.5 cursor-pointer items-center gap-1.5 rounded-[7px] px-2.5 py-1 text-[0.8125rem] font-medium"
          >
            {validationMode === "lenient" ? (
              <ShieldCheck className="h-3.5 w-3.5 text-[var(--status-repaired)]" aria-hidden="true" />
            ) : (
              <ShieldAlert className="h-3.5 w-3.5 text-[var(--status-warning)]" aria-hidden="true" />
            )}
            <span>{validationMode === "lenient" ? "智能容错" : "严格审计"}</span>
          </button>

          {onOpenModelSettings && (
            <ComposerModelPicker
              providers={providers}
              activeProviderId={activeProviderId}
              activeModelId={activeModelId}
              effectiveModel={effectiveModel}
              onSelectModel={(pid, mid) => onSelectModel?.(pid, mid)}
              onManageModels={onOpenModelSettings}
            />
          )}
        </div>

        <div className="flex items-center gap-2.5">
          <span className="hidden text-xs text-[var(--text-muted)] sm:inline">
            Enter 发送 · Shift+Enter 换行
          </span>

          {streaming ? (
            <button
              type="button"
              onClick={onStop}
              aria-label="停止生成"
              className="ukb-btn ukb-btn-danger ukb-interactive inline-flex min-h-8 cursor-pointer items-center gap-1.5 rounded-[8px] px-3 text-sm font-medium"
            >
              <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
              <span>停止</span>
            </button>
          ) : (
            <button
              type="button"
              onClick={onSubmit}
              disabled={disabled || !value.trim()}
              aria-label="发送问题"
              className="ukb-brand-btn ukb-interactive inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-[8px] disabled:cursor-not-allowed disabled:opacity-35"
            >
              <ArrowUp className="h-4 w-4" aria-hidden="true" />
            </button>
          )}
        </div>
      </div>
    </div>
  );
};
