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
  onSelectKb,
  onOpenCreateKb,
  onOpenNativeDir,
  onOpenDiagnose,
}) => {
  const activeKbMeta = kbs.find((item) => item.name === activeKb) ?? null;

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={onToggle}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="切换知识库工作区"
        className="inline-flex h-8 max-w-60 cursor-pointer items-center gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2.5 text-xs font-medium text-[var(--text-primary)] transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)]"
      >
        <span className="flex h-4.5 w-4.5 shrink-0 items-center justify-center rounded-md bg-[var(--accent-soft)] text-[var(--accent)]">
          <Database className="h-3 w-3" aria-hidden="true" />
        </span>
        <span className="truncate">{activeKb || "选择知识库"}</span>
        {activeKbMeta && (
          <span className="hidden rounded-full bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-muted)] tabular-nums sm:inline">
            {activeKbMeta.document_count}
          </span>
        )}
        <ChevronDown
          className={`h-3.5 w-3.5 shrink-0 text-[var(--text-muted)] transition-transform duration-150 ${
            open ? "rotate-180" : ""
          }`}
          aria-hidden="true"
        />
      </button>

      {open && (
        <div
          role="menu"
          aria-label="知识库列表与操作"
          className="absolute left-0 top-10 z-50 w-76 overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] shadow-[var(--shadow-popover)]"
        >
          <div className="border-b border-[var(--border-subtle)] px-3 py-2 text-[11px] font-semibold text-[var(--text-muted)]">
            知识库工作区 ({kbs.length})
          </div>

          <div className="max-h-60 overflow-y-auto p-1.5">
            {kbs.length === 0 ? (
              <div className="px-2.5 py-4 text-center text-xs text-[var(--text-muted)]">
                暂无本地知识库，请点击下方新建或挂载目录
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
                    className={`flex w-full cursor-pointer items-start gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors ${
                      selected
                        ? "bg-[var(--accent-soft)] text-[var(--accent)]"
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
                        <span className="truncate text-xs font-medium">{kb.name}</span>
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

          <div className="border-t border-[var(--border-subtle)] bg-[var(--bg-elevated)]/55 p-1.5">
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                onClose();
                onOpenCreateKb();
              }}
              className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs text-[var(--text-primary)] transition-colors hover:bg-[var(--bg-hover)]"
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
              className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs text-[var(--text-primary)] transition-colors hover:bg-[var(--bg-hover)]"
            >
              <FolderOpen className="h-3.5 w-3.5 text-[var(--text-muted)]" aria-hidden="true" />
              <span>从原生目录打开 / 挂载</span>
            </button>
            <button
              type="button"
              role="menuitem"
              disabled={!activeKb}
              onClick={() => {
                onClose();
                onOpenDiagnose();
              }}
              className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs text-[var(--status-warning)] transition-colors hover:bg-[var(--status-warning-soft)] disabled:cursor-not-allowed disabled:opacity-45"
            >
              <Wrench className="h-3.5 w-3.5" aria-hidden="true" />
              <span>损坏 KB 无打开诊断与修复</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
