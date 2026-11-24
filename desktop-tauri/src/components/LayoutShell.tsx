import React, { useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import {
  Activity,
  AlertTriangle,
  BookOpen,
  FolderOpen,
  LayoutDashboard,
  MessageSquare,
  Moon,
  Network,
  Plus,
  RefreshCw,
  Settings,
  ShieldCheck,
  Sparkles,
  Sun,
  UploadCloud,
  Wrench,
  X,
} from "lucide-react";
import { apiClient } from "../api/client";
import { pickDirectory } from "../api/tauriBridge";
import type { KbIntegrityReport, KbSummaryItem, NavSection } from "../api/types";
import { useAppStore } from "../store/useAppStore";

export interface LayoutShellProps {
  kbs: KbSummaryItem[];
  onRefreshKbs: () => void;
  children: React.ReactNode;
}

const NAV_ITEMS: Array<{
  id: NavSection;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}> = [
  { id: "overview", label: "概览仪表盘", icon: LayoutDashboard },
  { id: "import", label: "容错导入中心", icon: UploadCloud },
  { id: "wiki", label: "Wiki 知识库", icon: BookOpen },
  { id: "chat", label: "对话工作台", icon: MessageSquare },
  { id: "graph", label: "知识图谱", icon: Network },
  { id: "lint", label: "Lint 检查", icon: ShieldCheck },
  { id: "studio", label: "创作工坊", icon: Sparkles },
  { id: "settings", label: "设置中心", icon: Settings },
];

export const LayoutShell: React.FC<LayoutShellProps> = ({ kbs, onRefreshKbs, children }) => {
  const {
    theme,
    toggleTheme,
    activeNav,
    setActiveNav,
    activeKb,
    setActiveKb,
    connection,
    setConnection,
    runtimeEnv,
    sseState,
    getTaskCapsule,
  } = useAppStore();

  const [newKbOpen, setNewKbOpen] = useState(false);
  const [newKbName, setNewKbName] = useState("");
  const [newKbPath, setNewKbPath] = useState("");
  const [creating, setCreating] = useState(false);
  const [createErr, setCreateErr] = useState<string | null>(null);

  const [repairOpen, setRepairOpen] = useState(false);
  const [diagnosing, setDiagnosing] = useState(false);
  const [repairing, setRepairing] = useState(false);
  const [integrityReport, setIntegrityReport] = useState<KbIntegrityReport | null>(null);
  const [repairNotice, setRepairNotice] = useState<string | null>(null);
  const [dismissEnvHint, setDismissEnvHint] = useState(false);
  const [restartingSidecar, setRestartingSidecar] = useState(false);

  const capsule = getTaskCapsule();

  const handleOpenNativeDir = async () => {
    const dir = await pickDirectory("打开已有知识库目录或选择新位置");
    if (!dir) return;
    const baseName = dir.split(/[\\/]/).filter(Boolean).pop() ?? "custom-kb";
    setNewKbName(baseName);
    setNewKbPath(dir);
    setNewKbOpen(true);
  };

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
      setNewKbOpen(false);
      setNewKbName("");
      setNewKbPath("");
    } catch (err) {
      setCreateErr(err instanceof Error ? err.message : "创建知识库失败");
    } finally {
      setCreating(false);
    }
  };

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
    } catch (err) {
      setRepairNotice(err instanceof Error ? err.message : "修复失败");
    } finally {
      setRepairing(false);
    }
  };

  const handleRestartSidecar = async () => {
    setRestartingSidecar(true);
    try {
      const next = await apiClient.restartSidecar();
      setConnection(next);
      onRefreshKbs();
    } finally {
      setRestartingSidecar(false);
    }
  };

  const sseTone =
    sseState === "connected"
      ? "bg-emerald-500"
      : sseState === "reconnecting" || sseState === "connecting"
        ? "bg-amber-500 animate-pulse"
        : "bg-rose-500";

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-slate-50 text-slate-900 dark:bg-[#090d16] dark:text-slate-100">
      {/* Top Global Header Bar */}
      <header className="flex h-13 shrink-0 items-center justify-between gap-3 border-b border-slate-200 bg-white/90 px-4 backdrop-blur dark:border-slate-800/90 dark:bg-slate-900/85">
        <div className="flex min-w-0 items-center gap-3">
          {/* Brand */}
          <div className="flex items-center gap-2">
            <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-gradient-to-br from-sky-500 to-indigo-600 text-xs font-bold text-white shadow-xs">
              U
            </div>
            <div className="leading-tight">
              <div className="text-sm font-bold tracking-tight">UltraKB</div>
              <div className="text-[10px] font-medium text-slate-500 dark:text-slate-400">
                2.0 Workbench
              </div>
            </div>
          </div>

          <div className="h-5 w-px bg-slate-200 dark:bg-slate-800" />

          {/* KB Switcher */}
          <div className="flex items-center gap-1.5">
            <select
              aria-label="切换知识库"
              value={activeKb}
              onChange={(e) => setActiveKb(e.target.value)}
              className="h-8 max-w-48 rounded-lg border border-slate-200 bg-slate-50 px-2.5 text-xs font-medium text-slate-900 outline-none focus:border-sky-500 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            >
              {kbs.length === 0 ? (
                <option value="">暂无知识库</option>
              ) : (
                kbs.map((kb) => (
                  <option key={kb.name} value={kb.name}>
                    {kb.name} ({kb.document_count})
                  </option>
                ))
              )}
            </select>

            <button
              type="button"
              onClick={() => setNewKbOpen(true)}
              title="新建知识库"
              className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              <Plus className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">新建</span>
            </button>

            <button
              type="button"
              onClick={() => void handleOpenNativeDir()}
              title="从原生目录打开或挂载知识库"
              className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              <FolderOpen className="h-3.5 w-3.5" />
              <span className="hidden md:inline">打开目录</span>
            </button>

            <button
              type="button"
              onClick={() => {
                setRepairOpen(true);
                void handleRunDiagnose();
              }}
              disabled={!activeKb}
              title="损坏 KB 无打开诊断与 -wal/-shm 一键恢复"
              className="inline-flex h-8 items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2 text-xs font-medium text-amber-700 hover:bg-amber-500/20 disabled:opacity-40 dark:text-amber-300"
            >
              <Wrench className="h-3.5 w-3.5" />
              <span className="hidden lg:inline">KB 诊断</span>
            </button>
          </div>
        </div>

        {/* Right Status Capsule & Controls */}
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setActiveNav("import")}
            data-testid="task-status-capsule"
            className="flex items-center gap-2 rounded-full border border-slate-200 bg-slate-100/80 px-3 py-1 text-xs transition hover:border-sky-400 dark:border-slate-700/80 dark:bg-slate-800/80"
          >
            <Activity
              className={`h-3.5 w-3.5 ${
                capsule.running > 0 ? "animate-pulse text-sky-500" : "text-slate-400"
              }`}
            />
            <span className="font-medium">
              {capsule.running > 0 ? `运行 ${capsule.running}` : "空闲"}
            </span>
            {capsule.autoRepaired > 0 && (
              <span className="rounded-full bg-emerald-500/15 px-1.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-300">
                修复 {capsule.autoRepaired}
              </span>
            )}
            {capsule.softWarnings > 0 && (
              <span className="rounded-full bg-amber-500/15 px-1.5 text-[11px] font-medium text-amber-700 dark:text-amber-300">
                警告 {capsule.softWarnings}
              </span>
            )}
            {capsule.deferredPages > 0 && (
              <span className="rounded-full bg-sky-500/15 px-1.5 text-[11px] font-medium text-sky-700 dark:text-sky-300">
                待补页 {capsule.deferredPages}
              </span>
            )}
            {capsule.failed > 0 && (
              <span className="rounded-full bg-rose-500/15 px-1.5 text-[11px] font-medium text-rose-700 dark:text-rose-300">
                失败 {capsule.failed}
              </span>
            )}
          </button>

          {/* Sidecar / SSE Status */}
          <button
            type="button"
            onClick={() => void handleRestartSidecar()}
            title={
              connection?.online
                ? `Sidecar 已连接 (${connection.baseUrl}) · SSE: ${sseState}`
                : connection?.statusMessage || "Sidecar 离线，点击重试连接"
            }
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 text-xs text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
          >
            <span className={`h-2 w-2 rounded-full ${sseTone}`} />
            <span className="hidden xl:inline">
              {connection?.online ? `Sidecar :${connection.port}` : "Sidecar 离线"}
            </span>
            <RefreshCw className={`h-3 w-3 ${restartingSidecar ? "animate-spin" : ""}`} />
          </button>

          <button
            type="button"
            onClick={toggleTheme}
            aria-label="切换深浅主题"
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
          >
            {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
        </div>
      </header>

      {/* Linux WebKitGTK DMA-BUF Hint Banner */}
      {runtimeEnv?.webkitDmabufHint && !dismissEnvHint && (
        <div className="flex items-center justify-between gap-2 border-b border-amber-500/30 bg-amber-500/10 px-4 py-1.5 text-xs text-amber-800 dark:text-amber-200">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            <span>{runtimeEnv.webkitDmabufHint}</span>
          </div>
          <button
            type="button"
            onClick={() => setDismissEnvHint(true)}
            className="rounded p-0.5 hover:bg-amber-500/20"
            aria-label="关闭提示"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Main Body: Left Navigation Rail + Workspace Content */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <aside className="flex w-52 shrink-0 flex-col border-r border-slate-200 bg-white/75 p-2.5 dark:border-slate-800/90 dark:bg-slate-900/50">
          <nav className="space-y-1" aria-label="主导航">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = activeNav === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setActiveNav(item.id)}
                  className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs font-medium transition ${
                    active
                      ? "bg-sky-500/15 text-sky-700 shadow-2xs dark:bg-sky-500/20 dark:text-sky-300"
                      : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800/70 dark:hover:text-slate-100"
                  }`}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  <span className="truncate">{item.label}</span>
                  {item.id === "import" && capsule.deferredPages > 0 && (
                    <span className="ml-auto rounded-full bg-sky-500/20 px-1.5 text-[10px] font-semibold text-sky-600 dark:text-sky-300">
                      {capsule.deferredPages}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          <div className="mt-auto rounded-lg border border-slate-200/80 bg-slate-50/90 p-2.5 text-[11px] text-slate-500 dark:border-slate-800 dark:bg-slate-900/70 dark:text-slate-400">
            <div className="font-medium text-slate-700 dark:text-slate-300">安全通信已启用</div>
            <div className="mt-0.5 leading-relaxed">
              仅监听 127.0.0.1 随机端口，图片与预览经 <code className="font-mono">ultrakb-asset://</code> 注入鉴权。
            </div>
          </div>
        </aside>

        <main className="min-w-0 flex-1 overflow-auto p-5">{children}</main>
      </div>

      {/* Create / Open KB Dialog */}
      <Dialog.Root open={newKbOpen} onOpenChange={setNewKbOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-40 bg-black/50 backdrop-blur-xs" />
          <Dialog.Content className="fixed left-1/2 top-1/2 z-50 w-full max-w-md -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-slate-200 bg-white p-5 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <Dialog.Title className="text-base font-semibold">新建或注册本地知识库</Dialog.Title>
            <Dialog.Description className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              在默认根目录创建新知识库，或指定任意本机绝对目录直接挂载。
            </Dialog.Description>
            <form onSubmit={(e) => void handleCreateKb(e)} className="mt-4 space-y-3">
              <div>
                <label className="mb-1 block text-xs font-medium">知识库名称</label>
                <input
                  type="text"
                  required
                  value={newKbName}
                  onChange={(e) => setNewKbName(e.target.value)}
                  placeholder="例如：research-notes"
                  className="w-full rounded-lg border border-slate-300 bg-transparent px-3 py-2 text-xs outline-none focus:border-sky-500 dark:border-slate-700"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium">自定义绝对目录（可选）</label>
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={newKbPath}
                    onChange={(e) => setNewKbPath(e.target.value)}
                    placeholder="留空则使用默认 kb_root"
                    className="flex-1 rounded-lg border border-slate-300 bg-transparent px-3 py-2 font-mono text-xs outline-none focus:border-sky-500 dark:border-slate-700"
                  />
                  <button
                    type="button"
                    onClick={async () => {
                      const d = await pickDirectory("选择目录");
                      if (d) setNewKbPath(d);
                    }}
                    className="rounded-lg border border-slate-300 px-3 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    浏览
                  </button>
                </div>
              </div>
              {createErr && <p className="text-xs text-rose-500">{createErr}</p>}
              <div className="flex justify-end gap-2 pt-2">
                <Dialog.Close asChild>
                  <button
                    type="button"
                    className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs dark:border-slate-700"
                  >
                    取消
                  </button>
                </Dialog.Close>
                <button
                  type="submit"
                  disabled={creating}
                  className="rounded-lg bg-sky-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50"
                >
                  {creating ? "创建中..." : "确定"}
                </button>
              </div>
            </form>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>

      {/* Corrupted KB Diagnosis & Recovery Dialog */}
      <Dialog.Root open={repairOpen} onOpenChange={setRepairOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-40 bg-black/50 backdrop-blur-xs" />
          <Dialog.Content className="fixed left-1/2 top-1/2 z-50 w-full max-w-lg -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-slate-200 bg-white p-5 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <Dialog.Title className="flex items-center gap-2 text-base font-semibold">
              <Wrench className="h-4 w-4 text-amber-500" />
              知识库无打开诊断与安全恢复（{activeKb}）
            </Dialog.Title>
            <Dialog.Description className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              检测网盘同步或异常断电导致的 SQLite 缺失 <code className="font-mono">-wal/-shm</code> 协调文件与残留修复标记，支持无损一致性校验与恢复。
            </Dialog.Description>

            <div className="mt-4 space-y-3">
              {diagnosing ? (
                <div className="py-6 text-center text-xs text-slate-500">正在执行 SQLite 完整性检查...</div>
              ) : integrityReport ? (
                <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs dark:border-slate-800 dark:bg-slate-950/60">
                  <div className="flex items-center justify-between">
                    <span className="font-medium">健康状态</span>
                    <span
                      className={`rounded-full px-2 py-0.5 font-semibold ${
                        integrityReport.healthy
                          ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                          : "bg-amber-500/15 text-amber-600 dark:text-amber-400"
                      }`}
                    >
                      {integrityReport.healthy ? "正常" : "需要关注"}
                    </span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-slate-500">缺失 -wal/-shm 协调文件</span>
                    <span>
                      {integrityReport.missing_wal_shm
                        ? integrityReport.recoverable_wal_shm
                          ? "是（可安全重建）"
                          : "是（主库校验未通过）"
                        : "否"}
                    </span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-slate-500">存在历史 needs-repair.json</span>
                    <span>{integrityReport.repair_marker_present ? "是" : "否"}</span>
                  </div>
                  {integrityReport.issues.length > 0 && (
                    <ul className="list-disc space-y-1 pl-4 text-amber-700 dark:text-amber-300">
                      {integrityReport.issues.map((issue, idx) => (
                        <li key={idx}>{issue}</li>
                      ))}
                    </ul>
                  )}
                  {integrityReport.guidance.length > 0 && (
                    <p className="text-slate-600 dark:text-slate-400">
                      建议：{integrityReport.guidance.join(" ")}
                    </p>
                  )}
                </div>
              ) : null}

              {repairNotice && (
                <div className="rounded-lg border border-sky-500/30 bg-sky-500/10 p-2.5 text-xs text-sky-700 dark:text-sky-300">
                  {repairNotice}
                </div>
              )}

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => void handleRunDiagnose()}
                  disabled={diagnosing}
                  className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs dark:border-slate-700"
                >
                  重新诊断
                </button>
                <button
                  type="button"
                  onClick={() => void handleRunRepair()}
                  disabled={repairing}
                  className="rounded-lg bg-amber-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-amber-500 disabled:opacity-50"
                >
                  {repairing ? "恢复中..." : "一键安全恢复"}
                </button>
                <Dialog.Close asChild>
                  <button
                    type="button"
                    className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs text-white dark:bg-slate-700"
                  >
                    关闭
                  </button>
                </Dialog.Close>
              </div>
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </div>
  );
};
