import React from "react";
import { Check, ChevronDown, Database, FolderOpen, Plus, Wrench } from "lucide-react";
import type { KbSummaryItem } from "../api/types";

export interface KbSwitcherDropdownProps {
  open: boolean;
  onToggle: () => void;
  onClose: () => void;
  containerRef: React.RefObject<HTMLDivElement | null>;
  kbs: KbSummaryItem[];
  activeKb: string;
  compact?: boolean;
  onSelectKb: (kbName: string) => void;
  onOpenCreateKb: () => void;
  onOpenNativeDir: () => void;
  onOpenDiagnose: () => void;
}

export const KbSwitcherDropdown: React.FC<KbSwitcherDropdownProps> = ({
  open,
  onToggle,
  onClose,
  containerRef,
  kbs,
  activeKb,
  compact = false,
  onSelectKb,
  onOpenCreateKb,
  onOpenNativeDir,
  onOpenDiagnose,
}) => {
  const activeKbMeta = kbs.find((item) => item.name === activeKb) ?? null;

  return (
    <div ref={containerRef} className="relative w-full">
      <button
        type="button"
        onClick={onToggle}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="切换知识库工作区"
        title={compact ? activeKb || "选择知识库" : undefined}
        className={`flex w-full cursor-pointer items-center gap-2 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-xs font-medium text-[var(--text-primary)] shadow-2xs transition-all hover:border-[var(--accent-border)] hover:shadow-xs ${
          compact ? "h-9 justify-center px-0" : "h-9 px-2.5"
        }`}
      >
        <span className="flex h-5.5 w-5.5 shrink-0 items-center justify-center rounded-full bg-[var(--accent-soft)] text-[var(--accent-text-soft)]">
          <Database className="h-3 w-3" aria-hidden="true" />
        </span>
        {!compact && (
          <>
            <span className="min-w-0 flex-1 truncate text-left">{activeKb || "选择知识库"}</span>
            {activeKbMeta && (
              <span className="rounded-full bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-muted)] tabular-nums">
                {activeKbMeta.document_count}
              </span>
            )}
            <ChevronDown
              className={`h-3.5 w-3.5 shrink-0 text-[var(--text-muted)] transition-transform duration-150 ${
                open ? "rotate-180" : ""
              }`}
              aria-hidden="true"
            />
          </>
        )}
      </button>

      {open && (
        <div
          role="menu"
          aria-label="知识库列表与操作"
          className={`absolute top-11 z-50 w-76 overflow-hidden rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] shadow-[var(--shadow-popover)] ${
            compact ? "left-0" : "left-0"
          }`}
        >
          <div className="flex items-center justify-between border-b border-[var(--border-subtle)] bg-[var(--bg-elevated)]/55 px-3.5 py-2.5 text-[11px] font-semibold text-[var(--text-muted)]">
            <span>知识库工作区</span>
            <span className="font-mono tabular-nums">{kbs.length}</span>
          </div>

          <div className="max-h-60 overflow-y-auto p-1.5">
            {kbs.length === 0 ? (
              <div className="px-3 py-5 text-center text-xs text-[var(--text-muted)]">
                暂无本地知识库，点击下方新建或打开目录
              </div>
            ) : (
              kbs.map((kb) => {
                const selected = kb.name === activeKb;
                return (
                  <button
                    key={kb.name}
                    type="button"
                    role="menuitemradio"
                    aria-checked={selected}
                    onClick={() => {
                      onSelectKb(kb.name);
                      onClose();
                    }}
                    className={`flex w-full cursor-pointer items-start gap-2.5 rounded-xl px-2.5 py-2 text-left transition-colors ${
                      selected
                        ? "bg-[var(--accent-soft)] text-[var(--accent-text-soft)]"
                        : "text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                    }`}
                  >
                    <div className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center">
                      {selected ? (
                        <Check className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : (
                        <Database
                          className="h-3.5 w-3.5 text-[var(--text-muted)]"
                          aria-hidden="true"
                        />
                      )}
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate text-xs font-semibold">{kb.name}</span>
                        <span className="shrink-0 font-mono text-[10px] text-[var(--text-muted)] tabular-nums">
                          {kb.document_count} 篇
                        </span>
                      </div>
                      <div className="truncate font-mono text-[10px] text-[var(--text-muted)]">
                        {kb.path}
                      </div>
                    </div>
                  </button>
                );
              })
            )}
          </div>

          <div className="space-y-0.5 border-t border-[var(--border-subtle)] bg-[var(--bg-elevated)]/45 p-1.5">
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                onClose();
                onOpenCreateKb();
              }}
              className="flex w-full cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-xs font-medium text-[var(--text-primary)] transition-colors hover:bg-[var(--bg-hover)]"
            >
              <Plus className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
              <span>新建知识库</span>
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                onClose();
                onOpenNativeDir();
              }}
              className="flex w-full cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-xs font-medium text-[var(--text-primary)] transition-colors hover:bg-[var(--bg-hover)]"
            >
              <FolderOpen className="h-3.5 w-3.5 text-[var(--text-muted)]" aria-hidden="true" />
              <span>打开原生目录 / 挂载</span>
            </button>
            <button
              type="button"
              role="menuitem"
              disabled={!activeKb}
              onClick={() => {
                onClose();
                onOpenDiagnose();
              }}
              className="flex w-full cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-xs font-medium text-[var(--status-warning)] transition-colors hover:bg-[var(--status-warning-soft)] disabled:cursor-not-allowed disabled:opacity-45"
            >
              <Wrench className="h-3.5 w-3.5" aria-hidden="true" />
              <span>损坏 KB 一键诊断与修复</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
