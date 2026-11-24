import React, { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  BookOpen,
  CheckCircle2,
  Clock,
  Cpu,
  FileText,
  FolderUp,
  Layers,
  Sparkles,
  UploadCloud,
} from "lucide-react";
import { apiClient } from "../api/client";
import { pickImportPaths } from "../api/tauriBridge";
import { useAppStore } from "../store/useAppStore";

export const OverviewPage: React.FC = () => {
  const { activeKb, setActiveNav, tasksById, upsertTask, setActiveTaskId, diagnosticsBySource } =
    useAppStore();
  const [dragOver, setDragOver] = useState(false);
  const [quickStatus, setQuickStatus] = useState<string | null>(null);

  const statusQuery = useQuery({
    queryKey: ["kb-status", activeKb],
    queryFn: () => apiClient.getStatus(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const configQuery = useQuery({
    queryKey: ["kb-config", activeKb],
    queryFn: () => apiClient.getKbConfig(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const parsersQuery = useQuery({
    queryKey: ["parsers", activeKb],
    queryFn: () => apiClient.listParserProviders(activeKb || undefined),
    retry: false,
  });

  const deferredCount = useMemo(() => {
    let total = 0;
    for (const d of Object.values(diagnosticsBySource)) {
      total += d.deferred_pages.length;
    }
    for (const t of Object.values(tasksById)) {
      for (const u of t.units) total += u.deferred_pages.length;
    }
    return total;
  }, [diagnosticsBySource, tasksById]);

  const handleQuickImport = async (directories: boolean) => {
    if (!activeKb) {
      setQuickStatus("请先在顶部选择或新建一个知识库。");
      return;
    }
    const paths = await pickImportPaths(directories);
    if (!paths.length) return;
    try {
      const res = await apiClient.importLocal({ kb: activeKb, paths, recursive: directories });
      upsertTask({
        task_id: res.task_id,
        kb: activeKb,
        kind: "import",
        status: "running",
        units: [],
      });
      setActiveTaskId(res.task_id);
      setActiveNav("import");
    } catch (err) {
      setQuickStatus(err instanceof Error ? err.message : "提交导入任务失败");
    }
  };

  const handleDrop = async (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragOver(false);
    if (!activeKb) {
      setQuickStatus("请先选择或创建知识库后再拖放导入。");
      return;
    }
    const droppedPaths: string[] = [];
    for (const file of Array.from(e.dataTransfer.files)) {
      const nativePath = (file as File & { path?: string }).path;
      if (nativePath) droppedPaths.push(nativePath);
    }
    if (droppedPaths.length === 0) {
      setActiveNav("import");
      return;
    }
    try {
      const res = await apiClient.importLocal({ kb: activeKb, paths: droppedPaths });
      setActiveTaskId(res.task_id);
      setActiveNav("import");
    } catch (err) {
      setQuickStatus(err instanceof Error ? err.message : "拖放导入失败");
    }
  };

  const status = statusQuery.data;
  const dirs = status?.directories ?? {};
  const parsers = parsersQuery.data?.providers ?? [];

  return (
    <div className="mx-auto max-w-6xl space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight">知识库概览</h1>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            {activeKb
              ? `当前知识库：${activeKb} · 最近编译：${status?.last_compile || "尚未记录"}`
              : "尚未选择知识库，请在顶部新建或打开已有知识库目录。"}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void handleQuickImport(false)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-medium text-white shadow-xs hover:bg-sky-500"
          >
            <UploadCloud className="h-4 w-4" />
            选择文档导入
          </button>
          <button
            type="button"
            onClick={() => void handleQuickImport(true)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
          >
            <FolderUp className="h-4 w-4" />
            导入目录
          </button>
        </div>
      </div>

      {/* Offline / error hint */}
      {statusQuery.isError && (
        <div className="flex items-center gap-2.5 rounded-xl border border-amber-500/30 bg-amber-500/10 p-3.5 text-xs text-amber-800 dark:text-amber-200">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>
            无法读取当前知识库状态（{(statusQuery.error as Error).message}）。请确认本地 Sidecar
            已启动，或前往设置检查连接配置。
          </span>
        </div>
      )}

      {/* KPI Stat Cards */}
      <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900/70">
          <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
            <span>原始资料</span>
            <FileText className="h-4 w-4 text-sky-500" />
          </div>
          <div className="mt-2 text-2xl font-bold">{status?.raw_count ?? 0}</div>
          <div className="mt-1 text-[11px] text-slate-500">
            已索引：{status?.total_indexed ?? 0} 篇
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900/70">
          <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
            <span>Wiki 概念 / 实体</span>
            <BookOpen className="h-4 w-4 text-emerald-500" />
          </div>
          <div className="mt-2 text-2xl font-bold">
            {(dirs.concepts ?? 0) + (dirs.entities ?? 0)}
          </div>
          <div className="mt-1 text-[11px] text-slate-500">
            概念 {dirs.concepts ?? 0} · 实体 {dirs.entities ?? 0}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900/70">
          <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
            <span>文档摘要页</span>
            <Layers className="h-4 w-4 text-indigo-500" />
          </div>
          <div className="mt-2 text-2xl font-bold">{dirs.summaries ?? 0}</div>
          <div className="mt-1 text-[11px] text-slate-500">
            最近检查：{status?.last_lint || "尚未运行 Lint"}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900/70">
          <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
            <span>待补全衍生页</span>
            <Clock className="h-4 w-4 text-amber-500" />
          </div>
          <div className="mt-2 text-2xl font-bold">{deferredCount}</div>
          <button
            type="button"
            onClick={() => setActiveNav("import")}
            className="mt-1 text-[11px] font-medium text-sky-600 hover:underline dark:text-sky-400"
          >
            {deferredCount > 0 ? "前往导入中心一键补跑 →" : "全部衍生页均已完备"}
          </button>
        </div>
      </div>

      {/* Model & Parser Health Lights + Drag-and-Drop Zone */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {/* Health Lamps */}
        <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900/70">
          <div className="flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-sm font-semibold">
              <Cpu className="h-4 w-4 text-sky-500" />
              模型与解析器状态灯
            </h2>
            <button
              type="button"
              onClick={() => setActiveNav("settings")}
              className="text-xs text-sky-600 hover:underline dark:text-sky-400"
            >
              配置
            </button>
          </div>

          <div className="space-y-2 text-xs">
            <div className="flex items-center justify-between rounded-lg bg-slate-50 px-3 py-2 dark:bg-slate-800/60">
              <div>
                <div className="font-medium">LLM 编译模型</div>
                <div className="font-mono text-[11px] text-slate-500">
                  {configQuery.data?.model || "未读取"}
                </div>
              </div>
              <span
                className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${
                  configQuery.data?.has_api_key
                    ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                    : "bg-amber-500/15 text-amber-600 dark:text-amber-400"
                }`}
              >
                <CheckCircle2 className="h-3 w-3" />
                {configQuery.data?.has_api_key ? "密钥已配置" : "待配密钥"}
              </span>
            </div>

            {parsers.length > 0 ? (
              parsers.slice(0, 4).map((p) => (
                <div
                  key={p.provider_id}
                  className="flex items-center justify-between rounded-lg bg-slate-50 px-3 py-2 dark:bg-slate-800/60"
                >
                  <div>
                    <div className="font-medium">
                      {p.capabilities.display_name || p.provider_id}
                    </div>
                    <div className="text-[11px] text-slate-500">
                      {p.capabilities.extensions.slice(0, 4).join(" ")}
                    </div>
                  </div>
                  <span
                    className={`h-2.5 w-2.5 rounded-full ${
                      p.health === "available"
                        ? "bg-emerald-500"
                        : p.health === "degraded"
                          ? "bg-amber-500"
                          : "bg-slate-400"
                    }`}
                    title={p.reason || p.health}
                  />
                </div>
              ))
            ) : (
              <div className="rounded-lg border border-dashed border-slate-200 px-3 py-2.5 text-[11px] text-slate-500 dark:border-slate-700">
                内置轻量解析层（PyMuPDF / MarkItDown）就绪；可在设置中心探测 MinerU、Docling 或 VLM-OCR。
              </div>
            )}
          </div>
        </div>

        {/* Drag & Drop Quick Ingest Area */}
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => void handleDrop(e)}
          className={`col-span-1 flex flex-col items-center justify-center rounded-xl border-2 border-dashed p-6 text-center transition lg:col-span-2 ${
            dragOver
              ? "border-sky-500 bg-sky-500/10"
              : "border-slate-300 bg-white/70 hover:border-sky-400 dark:border-slate-700 dark:bg-slate-900/50"
          }`}
        >
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-sky-500/15 text-sky-600 dark:text-sky-400">
            <Sparkles className="h-6 w-6" />
          </div>
          <h3 className="mt-3 text-sm font-semibold">拖放本地文件或目录，零拷贝直导知识库</h3>
          <p className="mt-1 max-w-md text-xs leading-relaxed text-slate-500 dark:text-slate-400">
            默认开启 <strong>宽松容错（lenient）</strong> 模式：单页失败或格式偏差自动降级修复，绝不因局部异常中断整批导入。
          </p>
          <div className="mt-4 flex flex-wrap justify-center gap-2">
            <button
              type="button"
              onClick={() => void handleQuickImport(false)}
              className="rounded-lg bg-slate-900 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-slate-800 dark:bg-sky-500 dark:text-slate-950"
            >
              挑选文件
            </button>
            <button
              type="button"
              onClick={() => setActiveNav("import")}
              className="rounded-lg border border-slate-300 px-3.5 py-1.5 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            >
              批量 URL 与任务进度
            </button>
          </div>
          {quickStatus && <p className="mt-3 text-xs text-rose-500">{quickStatus}</p>}
        </div>
      </div>
    </div>
  );
};
