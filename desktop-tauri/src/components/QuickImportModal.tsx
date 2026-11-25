import React, { useEffect, useMemo, useState } from "react";
import { FileText, FolderOpen, Globe, Play, ShieldCheck, UploadCloud, X } from "lucide-react";
import { apiClient } from "../api/client";
import {
  isTauriRuntime,
  pickImportPaths,
  subscribeNativeDragDrop,
} from "../api/tauriBridge";
import type { ValidationMode } from "../api/types";
import { useAppStore } from "../store/useAppStore";
import { Button, Modal, Select, type SelectOption } from "./ui";

const VALIDATION_MODE_OPTIONS: SelectOption[] = [
  {
    value: "lenient",
    label: "智能容错 (lenient · 推荐)",
    description: "自动修复格式偏差，局部失败转待补队列",
    group: "导入校验策略",
  },
  {
    value: "strict",
    label: "严格审计 (strict)",
    description: "全量 Schema 与双链白名单强校验",
    group: "导入校验策略",
  },
];

export interface QuickImportModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export const QuickImportModal: React.FC<QuickImportModalProps> = ({ open, onOpenChange }) => {
  const {
    activeKb,
    preferredValidationMode,
    setPreferredValidationMode,
    upsertTask,
    setActiveTaskId,
    setTaskDrawerOpen,
    pushToast,
  } = useAppStore();

  const [modeTab, setModeTab] = useState<"local" | "urls">("local");
  const [dragOver, setDragOver] = useState(false);
  const [pendingPaths, setPendingPaths] = useState<string[]>([]);
  const [urlInput, setUrlInput] = useState("");
  const [submitting, setSubmitting] = useState(false);

  // Tauri v2 native drag-drop listener when QuickImportModal is open on the local tab
  useEffect(() => {
    if (!open || modeTab !== "local" || !isTauriRuntime()) {
      setDragOver(false);
      return;
    }
    let disposed = false;
    let unlisten: (() => void) | null = null;

    void subscribeNativeDragDrop((ev) => {
      if (disposed) return;
      if (ev.type === "enter" || ev.type === "over") {
        setDragOver(true);
      } else if (ev.type === "leave") {
        setDragOver(false);
      } else if (ev.type === "drop") {
        setDragOver(false);
        if (ev.paths.length > 0) {
          setPendingPaths((prev) => Array.from(new Set([...prev, ...ev.paths])));
        }
      }
    }).then((fn) => {
      if (disposed) fn();
      else unlisten = fn;
    });

    return () => {
      disposed = true;
      setDragOver(false);
      unlisten?.();
    };
  }, [open, modeTab]);

  const parsedUrls = useMemo(
    () =>
      urlInput
        .split(/\r?\n/)
        .map((s) => s.trim())
        .filter((s) => s.startsWith("http://") || s.startsWith("https://")),
    [urlInput],
  );

  const handlePick = async (directories: boolean) => {
    const picked = await pickImportPaths(directories);
    if (picked.length > 0) {
      setPendingPaths((prev) => Array.from(new Set([...prev, ...picked])));
    }
  };

  const handleSubmit = async () => {
    if (!activeKb) {
      pushToast({ title: "请先选择或创建一个知识库", tone: "warning" });
      return;
    }
    if (pendingPaths.length === 0 && parsedUrls.length === 0) {
      pushToast({ title: "请添加至少一个本地文件/目录或有效 URL", tone: "warning" });
      return;
    }
    setSubmitting(true);
    try {
      const res = await apiClient.importLocal({
        kb: activeKb,
        paths: pendingPaths.length > 0 ? pendingPaths : undefined,
        urls: parsedUrls.length > 0 ? parsedUrls : undefined,
        recursive: true,
        validation_mode: preferredValidationMode,
      });
      upsertTask(res.task);
      setActiveTaskId(res.task_id);
      setPendingPaths([]);
      setUrlInput("");
      onOpenChange(false);
      setTaskDrawerOpen(true);
      pushToast({
        title: `已提交导入（${res.submitted_count} 项）`,
        description: `右侧已展开实时 6 阶段进度抽屉`,
        tone: "success",
      });
    } catch (err) {
      pushToast({
        title: "提交导入失败",
        description: err instanceof Error ? err.message : String(err),
        tone: "error",
      });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title="快速导入资料到知识库"
      description={
        activeKb
          ? `目标工作区：${activeKb} · 零拷贝提交本地文件、目录或批量网页 URL`
          : "请先选择目标知识库"
      }
      size="lg"
    >
      <div className="space-y-4">
        {/* Mode Switcher + Unified Validation Mode Select */}
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div
            role="tablist"
            aria-label="导入方式"
            className="inline-flex rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-1 text-sm"
          >
            <button
              type="button"
              role="tab"
              aria-selected={modeTab === "local"}
              onClick={() => setModeTab("local")}
              className={`inline-flex cursor-pointer items-center gap-1.5 rounded-full px-3.5 py-1 font-medium transition-colors ${
                modeTab === "local"
                  ? "bg-[var(--bg-surface)] text-[var(--accent-text-soft)] shadow-[var(--shadow-xs)]"
                  : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              }`}
            >
              <UploadCloud className="h-4 w-4" aria-hidden="true" />
              本地文件 / 目录
              {pendingPaths.length > 0 && (
                <span className="rounded-full bg-[var(--accent-soft)] px-1.5 text-xs font-medium text-[var(--accent-text-soft)] tabular-nums">
                  {pendingPaths.length}
                </span>
              )}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={modeTab === "urls"}
              onClick={() => setModeTab("urls")}
              className={`inline-flex cursor-pointer items-center gap-1.5 rounded-full px-3.5 py-1 font-medium ${
                modeTab === "urls"
                  ? "bg-[var(--bg-surface)] text-[var(--accent-text-soft)] shadow-[var(--shadow-xs)]"
                  : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              }`}
            >
              <Globe className="h-4 w-4" aria-hidden="true" />
              批量 URL
              {parsedUrls.length > 0 && (
                <span className="rounded-full bg-[var(--accent-soft)] px-1.5 text-xs font-medium text-[var(--accent-text-soft)] tabular-nums">
                  {parsedUrls.length}
                </span>
              )}
            </button>
          </div>

          <div className="w-60">
            <Select
              ariaLabel="本次导入校验模式"
              size="sm"
              leadingIcon={<ShieldCheck className="h-4 w-4" />}
              value={preferredValidationMode}
              onValueChange={(next) => setPreferredValidationMode(next as ValidationMode)}
              options={VALIDATION_MODE_OPTIONS}
            />
          </div>
        </div>

        {modeTab === "local" ? (
          <div
            onDragOver={(e) => {
              if (isTauriRuntime()) return;
              e.preventDefault();
              setDragOver(true);
            }}
            onDragLeave={() => {
              if (isTauriRuntime()) return;
              setDragOver(false);
            }}
            onDrop={(e) => {
              if (isTauriRuntime()) return;
              e.preventDefault();
              setDragOver(false);
              const added: string[] = [];
              for (const file of Array.from(e.dataTransfer.files)) {
                const p = (file as File & { path?: string }).path;
                if (p) added.push(p);
              }
              if (added.length > 0) {
                setPendingPaths((prev) => Array.from(new Set([...prev, ...added])));
              }
            }}
            className={`ukb-surface-transition rounded-2xl border border-dashed p-6 text-center ${
              dragOver
                ? "border-[var(--accent)] bg-[var(--accent-soft)]/55"
                : "border-[var(--border-strong)] bg-[var(--bg-elevated)]/45"
            }`}
          >
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-[var(--bg-surface)] text-[var(--accent)] shadow-[var(--shadow-card)]">
              <UploadCloud className="h-5 w-5" aria-hidden="true" />
            </div>
            <p className="mt-3 text-sm font-semibold text-[var(--text-primary)]">
              拖放 PDF / Office / Markdown 或文件夹到此
            </p>
            <p className="mt-1 text-[0.8125rem] leading-normal text-[var(--text-muted)]">
              零拷贝直导 · 提交后自动在右侧滑出进度与容错诊断抽屉
            </p>
            <div className="mt-4 flex justify-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                icon={<FileText className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
                onClick={() => void handlePick(false)}
              >
                选择本地文件
              </Button>
              <Button
                variant="secondary"
                size="sm"
                icon={<FolderOpen className="h-4 w-4 text-[var(--accent)]" aria-hidden="true" />}
                onClick={() => void handlePick(true)}
              >
                选择整个目录
              </Button>
            </div>

            {pendingPaths.length > 0 && (
              <ul className="mt-4 max-h-36 space-y-1.5 overflow-y-auto border-t border-[var(--border-divider)] pt-3 text-left">
                {pendingPaths.map((p) => (
                  <li
                    key={p}
                    className="flex items-center justify-between gap-2 rounded-xl bg-[var(--bg-surface)] px-3 py-2 font-mono text-[0.8125rem] text-[var(--text-primary)]"
                  >
                    <span className="truncate">{p}</span>
                    <button
                      type="button"
                      onClick={() => setPendingPaths((prev) => prev.filter((x) => x !== p))}
                      aria-label={`移除 ${p}`}
                      className="inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-full text-[var(--text-muted)] hover:bg-[var(--status-error-soft)] hover:text-[var(--status-error)]"
                    >
                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        ) : (
          <div>
            <label
              htmlFor="quick-import-urls"
              className="mb-1.5 block text-sm font-medium text-[var(--text-secondary)]"
            >
              粘贴网页文章或远端 PDF 链接（每行一条）
            </label>
            <textarea
              id="quick-import-urls"
              rows={5}
              value={urlInput}
              onChange={(e) => setUrlInput(e.target.value)}
              placeholder={"https://arxiv.org/pdf/2401.00001.pdf\nhttps://example.com/engineering-blog"}
              className="ukb-field w-full rounded-2xl p-3.5 font-mono text-[0.84375rem] leading-relaxed text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
          </div>
        )}

        <div className="flex items-center justify-end gap-2 pt-1">
          <Button variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            variant="primary"
            size="sm"
            loading={submitting}
            disabled={!activeKb || (pendingPaths.length === 0 && parsedUrls.length === 0)}
            icon={<Play className="h-4 w-4" aria-hidden="true" />}
            onClick={() => void handleSubmit()}
          >
            {submitting ? "正在入队..." : "开始零拷贝导入"}
          </Button>
        </div>
      </div>
    </Modal>
  );
};
