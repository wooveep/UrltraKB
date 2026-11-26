import React, { useEffect, useMemo, useState } from "react";
import { FolderOpen } from "lucide-react";
import { apiClient } from "../api/client";
import { pickDirectory } from "../api/tauriBridge";
import type { KbIntegrityReport } from "../api/types";
import { useAppStore } from "../store/useAppStore";
import { inferKbNameFromPath, sanitizeKbName } from "../utils/kbName";
import { Badge, Button, Modal } from "./ui";

export interface WorkspaceDialogsProps {
  activeKb: string;
  failedOpenPath?: string;
  kbRoot?: string;
  newKbOpen: boolean;
  onNewKbOpenChange: (open: boolean) => void;
  initialKbName?: string;
  initialKbPath?: string;
  repairOpen: boolean;
  onRepairOpenChange: (open: boolean) => void;
  onRefreshKbs: () => void;
}

export const WorkspaceDialogs: React.FC<WorkspaceDialogsProps> = ({
  activeKb,
  failedOpenPath,
  kbRoot,
  newKbOpen,
  onNewKbOpenChange,
  initialKbName = "",
  initialKbPath = "",
  repairOpen,
  onRepairOpenChange,
  onRefreshKbs,
}) => {
  const { setActiveKb, pushToast } = useAppStore();

  const [newKbName, setNewKbName] = useState(initialKbName);
  const [newKbPath, setNewKbPath] = useState(initialKbPath);
  const [creating, setCreating] = useState(false);
  const [createErr, setCreateErr] = useState<string | null>(null);
  const [failedPath, setFailedPath] = useState<string | null>(null);

  const [diagnosing, setDiagnosing] = useState(false);
  const [repairing, setRepairing] = useState(false);
  const [integrityReport, setIntegrityReport] = useState<KbIntegrityReport | null>(null);
  const [repairNotice, setRepairNotice] = useState<string | null>(null);
  const [repairPath, setRepairPath] = useState<string | null>(null);
  const diagnosisPath = repairPath ?? failedOpenPath;
  const repairTarget = diagnosisPath || activeKb;

  useEffect(() => {
    if (newKbOpen) {
      setNewKbName(initialKbName);
      setNewKbPath(initialKbPath);
      setCreateErr(null);
      setFailedPath(null);
    }
  }, [newKbOpen, initialKbName, initialKbPath]);

  const previewTargetPath = useMemo(() => {
    const explicit = newKbPath.trim();
    if (explicit) return explicit;
    const baseRoot = (kbRoot || "~/Documents/UltraKB").replace(/[\\/]+$/, "");
    const folder = newKbName.trim() || "<知识库名称>";
    const sep = baseRoot.includes("\\") ? "\\" : "/";
    return `${baseRoot}${sep}${folder}`;
  }, [kbRoot, newKbName, newKbPath]);

  const handlePickKbFolder = async () => {
    try {
      const dir = await pickDirectory("选择知识库存放目录或已有知识库文件夹");
      if (!dir) return;
      setNewKbPath(dir);
      if (!newKbName.trim()) {
        setNewKbName(inferKbNameFromPath(dir));
      }
    } catch (err) {
      setCreateErr(
        err instanceof Error
          ? `无法打开系统目录选择器：${err.message}，您可手动输入绝对路径。`
          : "无法打开系统目录选择器，您可手动输入绝对路径。",
      );
    }
  };

  const handleRunDiagnose = async () => {
    if (!repairTarget) return;
    setDiagnosing(true);
    setRepairNotice(null);
    try {
      const report = await apiClient.diagnoseKb(diagnosisPath ? { path: diagnosisPath } : activeKb);
      setIntegrityReport(report);
    } catch (err) {
      setIntegrityReport({
        kb_dir: repairTarget,
        healthy: false,
        needs_repair: true,
        db_exists: false,
        wal_exists: false,
        shm_exists: false,
        missing_wal_shm: false,
        recoverable_wal_shm: false,
        symlink_violation: false,
        repair_marker_present: false,
        journals: [],
        pages_count: 0,
        issues: [err instanceof Error ? err.message : "无法连接到诊断接口，请确认 Sidecar 已启动"],
        guidance: ["可尝试执行一键安全恢复或检查数据库文件权限。"],
      });
    } finally {
      setDiagnosing(false);
    }
  };

  useEffect(() => {
    if (repairOpen && repairTarget) {
      setIntegrityReport(null);
      void handleRunDiagnose();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repairOpen, repairTarget, diagnosisPath]);

  const changeRepairOpen = (open: boolean) => {
    if (!open) setRepairPath(null);
    onRepairOpenChange(open);
  };

  const handleCreateKb = async (e: React.FormEvent) => {
    e.preventDefault();
    const rawTrimmed = newKbName.trim();
    if (!rawTrimmed) return;
    const safeName = sanitizeKbName(rawTrimmed, "");
    if (!safeName) {
      setCreateErr("知识库名称需包含至少一个中英文字符、数字、下划线或连字符。");
      return;
    }
    setCreating(true);
    setCreateErr(null);
    setFailedPath(null);
    const path = newKbPath.trim();
    try {
      const res = await apiClient.initKb({
        kb: safeName,
        path: path || null,
        open_existing: true,
      });
      setActiveKb(res.kb || safeName);
      onRefreshKbs();
      onNewKbOpenChange(false);
      setNewKbName("");
      setNewKbPath("");
      const name = res.kb || safeName;
      const title = res.created
        ? `知识库「${name}」已创建并切换`
        : res.upgraded_from != null
          ? `已打开并升级本地知识库「${name}」`
          : `已打开本地知识库「${name}」`;
      pushToast({
        title,
        tone: "success",
      });
    } catch (err) {
      setCreateErr(err instanceof Error ? err.message : "无法创建或打开知识库");
      if (/^(?:\/|~\/|[A-Za-z]:[\\/]|\\\\)/.test(path)) setFailedPath(path);
    } finally {
      setCreating(false);
    }
  };

  const handleRunRepair = async () => {
    if (!repairTarget) return;
    setRepairing(true);
    setRepairNotice(null);
    try {
      const res = await apiClient.recoverKb({
        ...(diagnosisPath ? { path: diagnosisPath } : { kb: activeKb }),
        rebuild_wal_shm: true,
        run_repair: true,
      });
      const summary =
        res.messages.length > 0
          ? res.messages.join("；")
          : res.recovered
            ? "已完成数据库一致性校验与修复"
            : "恢复未完全通过，请查看诊断详情";
      await handleRunDiagnose();
      setRepairNotice(summary);
      onRefreshKbs();
      pushToast({
        title: res.recovered ? "知识库修复已完成" : "知识库修复未完成",
        description: summary,
        tone: res.recovered ? "success" : "warning",
      });
    } catch (err) {
      setRepairNotice(err instanceof Error ? err.message : "修复失败");
    } finally {
      setRepairing(false);
    }
  };

  return (
    <>
      <Modal
        open={newKbOpen && !repairOpen}
        onOpenChange={onNewKbOpenChange}
        title="新建或打开本地知识库"
        description="显式选择本机文件夹位置；确认后仅向下方显示的完整路径写入数据。"
        size="md"
      >
        <form onSubmit={(e) => void handleCreateKb(e)} className="space-y-4">
          <div>
            <label htmlFor="ukb-new-kb-name" className="mb-1.5 block text-sm font-medium">
              知识库名称
            </label>
            <input
              id="ukb-new-kb-name"
              type="text"
              required
              autoFocus
              value={newKbName}
              onChange={(e) => setNewKbName(e.target.value)}
              placeholder="例如：research-notes"
              className="ukb-field min-h-9 w-full rounded-[10px] px-3 py-2 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
          </div>

          <div>
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <label htmlFor="ukb-new-kb-path" className="text-sm font-medium">
                本地存放目录
              </label>
              <Button
                variant="subtle"
                size="xs"
                icon={<FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />}
                onClick={() => void handlePickKbFolder()}
              >
                选择本地文件夹
              </Button>
            </div>
            <input
              id="ukb-new-kb-path"
              type="text"
              value={newKbPath}
              onChange={(e) => setNewKbPath(e.target.value)}
              placeholder="点击上方“选择本地文件夹”，或输入本机绝对路径"
              className="ukb-field min-h-9 w-full rounded-[10px] px-3 py-2 font-mono text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
          </div>

          <div
            data-testid="kb-target-path-preview"
            className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-3.5 py-2.5 text-[0.8125rem]"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-[var(--text-secondary)]">即将使用的完整目标路径</span>
              <Badge tone={newKbPath.trim() ? "accent" : "neutral"}>
                {newKbPath.trim() ? "已显式指定" : "建议文档目录"}
              </Badge>
            </div>
            <p className="mt-1 break-all font-mono text-xs text-[var(--text-primary)]">
              {previewTargetPath}
            </p>
            <p className="mt-1 text-xs text-[var(--text-muted)]">
              仅在您点击下方确认按钮后创建或挂载该目录，绝不暗自写入隐藏配置目录。
            </p>
          </div>

          {createErr && (
            <div
              className="ukb-semantic-card ukb-semantic-error rounded-xl px-3.5 py-2.5 text-[0.8125rem] text-[var(--status-error)]"
            >
              <p role="alert">{createErr}</p>
              {failedPath === newKbPath.trim() && (
                <Button
                  className="mt-2 flex"
                  size="sm"
                  onClick={() => {
                    setRepairPath(failedPath);
                    changeRepairOpen(true);
                  }}
                >
                  诊断此知识库目录
                </Button>
              )}
            </div>
          )}

          <div className="flex justify-end gap-2 pt-1">
            <Button variant="ghost" size="sm" onClick={() => onNewKbOpenChange(false)}>
              取消
            </Button>
            <Button type="submit" variant="primary" size="sm" loading={creating}>
              {creating ? "创建中..." : "确认创建并切换"}
            </Button>
          </div>
        </form>
      </Modal>

      <Modal
        open={repairOpen}
        onOpenChange={changeRepairOpen}
        title={`知识库存储诊断与安全恢复 · ${repairTarget}`}
        description="检查 SQLite 协调文件和残留修复标记。缺失 WAL 时，请找回原 WAL 或从已验证备份恢复。"
        size="md"
      >
        <div className="space-y-4">
          {diagnosing ? (
            <div className="py-8 text-center text-sm text-[var(--text-muted)]">
              正在执行 SQLite 完整性检查...
            </div>
          ) : integrityReport ? (
            <div className="space-y-2.5 rounded-xl bg-[var(--bg-elevated)]/60 p-4 text-sm">
              <div className="flex items-center justify-between">
                <span className="font-medium text-[var(--text-secondary)]">健康状态</span>
                <Badge tone={integrityReport.healthy ? "repaired" : "warning"} dot>
                  {integrityReport.healthy ? "健康正常" : "需要关注"}
                </Badge>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[var(--text-muted)]">缺失 -wal/-shm 协调文件</span>
                <span className="font-medium">
                  {integrityReport.missing_wal_shm
                    ? integrityReport.recoverable_wal_shm
                      ? "是（可从现有 WAL 重建 SHM）"
                      : integrityReport.wal_exists
                        ? "是（请查看诊断）"
                        : "是（缺失 WAL）"
                    : "否"}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[var(--text-muted)]">存在历史 needs-repair.json</span>
                <span className="font-medium">
                  {integrityReport.repair_marker_present ? "是" : "否"}
                </span>
              </div>
              {integrityReport.issues.length > 0 && (
                <ul className="list-disc space-y-1 border-t border-[var(--border-divider)] pt-2.5 pl-4 text-[0.8125rem] text-[var(--status-warning)]">
                  {integrityReport.issues.map((issue, idx) => (
                    <li key={idx}>{issue}</li>
                  ))}
                </ul>
              )}
              {integrityReport.guidance.length > 0 && (
                <p className="text-[0.8125rem] leading-normal text-[var(--text-secondary)]">
                  建议：{integrityReport.guidance.join(" ")}
                </p>
              )}
            </div>
          ) : null}

          {repairNotice && (
            <div className="ukb-semantic-card ukb-semantic-accent rounded-xl p-3.5 text-sm text-[var(--text-primary)]">
              {repairNotice}
            </div>
          )}

          <div className="flex justify-end gap-2">
            <Button
              variant="secondary"
              size="sm"
              loading={diagnosing}
              onClick={() => void handleRunDiagnose()}
            >
              重新诊断
            </Button>
            <Button
              variant="primary"
              size="sm"
              loading={repairing}
              disabled={
                diagnosing || !integrityReport
                || (integrityReport.missing_wal_shm && !integrityReport.recoverable_wal_shm)
              }
              onClick={() => void handleRunRepair()}
            >
              {repairing ? "恢复中..." : "一键安全恢复"}
            </Button>
            <Button variant="ghost" size="sm" onClick={() => changeRepairOpen(false)}>
              关闭
            </Button>
          </div>
        </div>
      </Modal>
    </>
  );
};
