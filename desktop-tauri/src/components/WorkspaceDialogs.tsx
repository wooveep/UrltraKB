import React, { useEffect, useState } from "react";
import { apiClient } from "../api/client";
import { pickDirectory } from "../api/tauriBridge";
import type { KbIntegrityReport } from "../api/types";
import { useAppStore } from "../store/useAppStore";
import { Badge, Button, Modal } from "./ui";

export interface WorkspaceDialogsProps {
  activeKb: string;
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

  const [diagnosing, setDiagnosing] = useState(false);
  const [repairing, setRepairing] = useState(false);
  const [integrityReport, setIntegrityReport] = useState<KbIntegrityReport | null>(null);
  const [repairNotice, setRepairNotice] = useState<string | null>(null);

  useEffect(() => {
    if (newKbOpen) {
      setNewKbName(initialKbName);
      setNewKbPath(initialKbPath);
      setCreateErr(null);
    }
  }, [newKbOpen, initialKbName, initialKbPath]);

  const handleRunDiagnose = async () => {
    if (!activeKb) return;
    setDiagnosing(true);
    setRepairNotice(null);
    try {
      const report = await apiClient.diagnoseKb(activeKb);
      setIntegrityReport(report);
    } catch (err) {
      setIntegrityReport({
        kb_dir: activeKb,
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
    if (repairOpen && activeKb) {
      void handleRunDiagnose();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [repairOpen, activeKb]);

  const handleCreateKb = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = newKbName.trim();
    if (!trimmed) return;
    setCreating(true);
    setCreateErr(null);
    try {
      await apiClient.initKb({
        kb: trimmed,
        path: newKbPath.trim() ? newKbPath.trim() : null,
      });
      setActiveKb(trimmed);
      onRefreshKbs();
      onNewKbOpenChange(false);
      setNewKbName("");
      setNewKbPath("");
      pushToast({ title: `知识库 “${trimmed}” 已就绪`, tone: "success" });
    } catch (err) {
      setCreateErr(err instanceof Error ? err.message : "创建知识库失败");
    } finally {
      setCreating(false);
    }
  };

  const handleRunRepair = async () => {
    if (!activeKb) return;
    setRepairing(true);
    setRepairNotice(null);
    try {
      const res = await apiClient.recoverKb({
        kb: activeKb,
        rebuild_wal_shm: true,
        run_repair: true,
      });
      const summary =
        res.messages.length > 0
          ? res.messages.join("；")
          : res.recovered
            ? "已完成一致性校验与协调文件安全恢复"
            : "恢复未完全通过，请查看诊断详情";
      setRepairNotice(summary);
      await handleRunDiagnose();
      onRefreshKbs();
      pushToast({ title: "KB 一致性恢复已完成", description: summary, tone: "success" });
    } catch (err) {
      setRepairNotice(err instanceof Error ? err.message : "修复失败");
    } finally {
      setRepairing(false);
    }
  };

  return (
    <>
      <Modal
        open={newKbOpen}
        onOpenChange={onNewKbOpenChange}
        title="新建或挂载本地知识库"
        description="在默认根目录初始化新知识库，或指定任意本机绝对路径直接挂载。"
        size="sm"
      >
        <form onSubmit={(e) => void handleCreateKb(e)} className="space-y-4">
          <div>
            <label htmlFor="ukb-new-kb-name" className="mb-1.5 block text-xs font-medium">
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
              className="w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 py-2 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
            />
          </div>
          <div>
            <label htmlFor="ukb-new-kb-path" className="mb-1.5 block text-xs font-medium">
              自定义绝对目录（可选）
            </label>
            <div className="flex gap-2">
              <input
                id="ukb-new-kb-path"
                type="text"
                value={newKbPath}
                onChange={(e) => setNewKbPath(e.target.value)}
                placeholder="留空则使用默认 kb_root"
                className="flex-1 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 py-2 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
              />
              <Button
                variant="secondary"
                size="sm"
                onClick={async () => {
                  const d = await pickDirectory("选择知识库目录");
                  if (d) setNewKbPath(d);
                }}
              >
                浏览
              </Button>
            </div>
          </div>

          {createErr && (
            <div
              role="alert"
              className="rounded-lg border border-[var(--status-error-border)] bg-[var(--status-error-soft)] px-3 py-2 text-xs text-[var(--status-error)]"
            >
              {createErr}
            </div>
          )}

          <div className="flex justify-end gap-2 pt-1">
            <Button variant="ghost" size="sm" onClick={() => onNewKbOpenChange(false)}>
              取消
            </Button>
            <Button type="submit" variant="primary" size="sm" loading={creating}>
              {creating ? "创建中..." : "创建并切换"}
            </Button>
          </div>
        </form>
      </Modal>

      <Modal
        open={repairOpen}
        onOpenChange={onRepairOpenChange}
        title={`知识库无打开诊断与安全恢复 · ${activeKb}`}
        description="检测网盘同步或异常断电导致的 SQLite -wal/-shm 协调文件缺失及残留修复标记，支持无损一致性恢复。"
        size="md"
      >
        <div className="space-y-4">
          {diagnosing ? (
            <div className="py-8 text-center text-xs text-[var(--text-muted)]">
              正在执行 SQLite 完整性检查...
            </div>
          ) : integrityReport ? (
            <div className="space-y-2.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 p-3.5 text-xs">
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
                      ? "是（可安全重建）"
                      : "是（主库校验未通过）"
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
                <ul className="list-disc space-y-1 border-t border-[var(--border-subtle)] pt-2 pl-4 text-[var(--status-warning)]">
                  {integrityReport.issues.map((issue, idx) => (
                    <li key={idx}>{issue}</li>
                  ))}
                </ul>
              )}
              {integrityReport.guidance.length > 0 && (
                <p className="text-[11px] leading-relaxed text-[var(--text-secondary)]">
                  建议：{integrityReport.guidance.join(" ")}
                </p>
              )}
            </div>
          ) : null}

          {repairNotice && (
            <div className="rounded-lg border border-[var(--accent-border)] bg-[var(--accent-soft)] p-3 text-xs text-[var(--accent)]">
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
              onClick={() => void handleRunRepair()}
            >
              {repairing ? "恢复中..." : "一键安全恢复"}
            </Button>
            <Button variant="ghost" size="sm" onClick={() => onRepairOpenChange(false)}>
              关闭
            </Button>
          </div>
        </div>
      </Modal>
    </>
  );
};
