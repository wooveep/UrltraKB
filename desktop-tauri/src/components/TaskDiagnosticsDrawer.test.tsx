import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { apiClient } from "../api/client";
import type { RuntimeTaskDetail } from "../api/types";
import { useAppStore } from "../store/useAppStore";
import { TaskDiagnosticsDrawer } from "./TaskDiagnosticsDrawer";

const sampleTask: RuntimeTaskDetail = {
  task_id: "task-2026-001",
  kb: "ai-papers",
  kind: "import",
  status: "partial",
  updated_at: "2026-11-24T12:00:00Z",
  units: [
    {
      source_id: "src-paper-1",
      name: "Attention-Is-All-You-Need.pdf",
      stage: "compiling_pages",
      status: "PARTIAL_PUBLISHED",
      progress: { current: 8, total: 10, unit: "pages", percent: 80 },
      diagnostics: [
        {
          code: "ghost_wikilinks_stripped",
          severity: "auto_repaired",
          stage: "compiling_pages",
          message: "自动清理 2 个未定义双链",
          target_path: "wiki/concepts/self-attention.md",
          repair_action: "stripped_brackets",
          recoverable: false,
          suggested_action: "none",
        },
      ],
      deferred_pages: [
        {
          page_path: "wiki/concepts/multi-head.md",
          reason_message: "单页生成超时，已转入待补队列",
          stage: "compiling_pages",
          recoverable: true,
        },
      ],
    },
  ],
};

function renderWithQuery(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe("TaskDiagnosticsDrawer", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useAppStore.setState({
      activeKb: "ai-papers",
      activeTaskId: sampleTask.task_id,
      tasksById: { [sampleTask.task_id]: sampleTask },
      diagnosticsBySource: {},
      liveUsage: { prompt_tokens: 12450, completion_tokens: 3180, calls: 6 },
      lastHeartbeatAt: Date.now(),
    });
  });

  it("continues the saved page selection by task ID after a Sidecar restart", async () => {
    const interrupted = {
      ...sampleTask,
      status: "interrupted",
      queued_retry_recoverable: true,
      units: [],
    };
    const resumed = {
      ...sampleTask,
      task_id: "continued-task",
      retry_of: interrupted.task_id,
      status: "queued",
    };
    useAppStore.setState({ tasksById: { [interrupted.task_id]: interrupted } });
    vi.spyOn(apiClient, "listRuntimeTasks").mockResolvedValue({ tasks: [interrupted], total: 1 });
    const retry = vi.spyOn(apiClient, "retryRuntimeTask").mockResolvedValue({
      task_id: resumed.task_id,
      retry_of: interrupted.task_id,
      task: resumed,
    });

    renderWithQuery(<TaskDiagnosticsDrawer open={true} onOpenChange={vi.fn()} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "继续已选待补页" }));
    expect(retry).toHaveBeenCalledWith(interrupted.task_id);
    expect(useAppStore.getState().activeTaskId).toBe(resumed.task_id);
  });

  it("uses persisted pending pages and clears a stale task's selection when the last page resolves", async () => {
    vi.spyOn(apiClient, "listRuntimeTasks").mockResolvedValue({ tasks: [sampleTask], total: 1 });
    const user = userEvent.setup();
    const pending = { page_path: "wiki/concepts/current.md", status: "pending" };
    const resolved = { page_path: "wiki/concepts/resolved.md", status: "resolved" };
    const snapshot = {
      kb: sampleTask.kb,
      source_id: sampleTask.units[0].source_id,
      diagnostics: [],
      deferred_pages: [pending, resolved],
    };
    useAppStore.getState().upsertSourceDiagnostics(snapshot);
    renderWithQuery(<TaskDiagnosticsDrawer open onOpenChange={vi.fn()} />);

    expect(screen.getByText(pending.page_path)).toBeInTheDocument();
    expect(screen.queryByText(resolved.page_path)).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "重试单页" })).toHaveLength(1);
    expect(useAppStore.getState().getTaskCapsule().deferredPages).toBe(1);
    await user.click(screen.getByRole("checkbox", { name: /勾选补跑/ }));

    act(() => useAppStore.getState().upsertSourceDiagnostics({ ...snapshot, deferred_pages: [] }));
    expect(screen.queryByRole("checkbox", { name: /勾选补跑/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /补跑已选/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "重试单页" })).not.toBeInTheDocument();
    expect(useAppStore.getState().getTaskCapsule().deferredPages).toBe(0);
  });

  it("renders 6-stage progress, telemetry, diagnostics, and triggers single-page retry", async () => {
    const user = userEvent.setup();
    vi.spyOn(apiClient, "listRuntimeTasks").mockResolvedValue({
      tasks: [sampleTask],
      total: 1,
    });
    const retrySpy = vi.spyOn(apiClient, "retrySourcePages").mockResolvedValue({
      task_id: "task-2026-002",
      source_id: "src-paper-1",
      kb: "ai-papers",
      mode: "refresh_pages",
      page_paths: ["wiki/concepts/multi-head.md"],
      task: sampleTask,
    });

    const onOpenChange = vi.fn();
    renderWithQuery(<TaskDiagnosticsDrawer open={true} onOpenChange={onOpenChange} />);

    expect(screen.getByRole("heading", { level: 1, name: "任务与容错诊断抽屉" })).toBeInTheDocument();
    expect(screen.getAllByText(/Attention-Is-All-You-Need\.pdf/).length).toBeGreaterThanOrEqual(1);
    expect(await screen.findByText(/12,450 in/)).toBeInTheDocument();
    expect(screen.getByText(/自动清理 2 个未定义双链/)).toBeInTheDocument();
    expect(screen.getByText(/wiki\/concepts\/multi-head\.md/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "重试单页" }));
    expect(retrySpy).toHaveBeenCalledWith("src-paper-1", {
      kb: "ai-papers",
      page_paths: ["wiki/concepts/multi-head.md"],
      deferred_only: true,
    });

    await user.click(screen.getByRole("button", { name: "关闭任务与诊断抽屉" }));
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("synthesizes hard_error diagnostics, real source_id, and usage for blocked deadline tasks", async () => {
    const { normalizeRuntimeTask } = await import("../api/taskNormalizer");
    const blockedRaw = {
      id: "7582ad77eb444a5584659e82f7bd9319",
      kb_dir: "/home/cloudyi/Documents/KB/test20261125",
      operation: "ImportFile",
      state: "blocked",
      stage: "blocked",
      total: 1,
      error: "执行预算或时限已用尽；已提交结果保留，请手动重试剩余项。",
      results: [
        {
          status: "blocked",
          error: "执行预算或时限已用尽；已提交结果保留，请手动重试剩余项。",
          resources: [],
          quality: [],
          unfinished: ["compilation"],
          changes: [
            "Source: 27993a38444347599ef4b983b3df8c79; revision: befb1da2; blocked",
            "Diagnostic: ModelDeadlineExceeded; Model execution deadline expired",
          ],
          import_units: [
            {
              unit_id: "5fc7b7caae1e41fe90a4b0921d484a3f",
              status: "blocked",
              name: "glusterfs 的那些事.pdf",
              error_type: "ModelDeadlineExceeded",
              message: "Model execution deadline expired",
              model_usage: {
                source_ids: ["27993a38444347599ef4b983b3df8c79"],
                current: {
                  input_total: 140224,
                  output_total: 101875,
                  requests: 34,
                },
              },
            },
          ],
        },
      ],
    };

    const normalized = normalizeRuntimeTask(blockedRaw);
    expect(normalized.units[0].source_id).toBe("27993a38444347599ef4b983b3df8c79");
    expect(normalized.usage?.prompt_tokens).toBe(140224);
    expect(normalized.usage?.calls).toBe(34);
    expect(normalized.units[0].diagnostics).toHaveLength(1);
    expect(normalized.units[0].diagnostics[0].code).toBe("ModelDeadlineExceeded");

    useAppStore.setState({
      activeKb: "test20261125",
      activeTaskId: normalized.task_id,
      tasksById: { [normalized.task_id]: normalized },
      diagnosticsBySource: {
        // Empty SQLite diagnostics must NOT wipe out synthesized task error diagnostics
        "27993a38444347599ef4b983b3df8c79": {
          source_id: "27993a38444347599ef4b983b3df8c79",
          kb: "test20261125",
          diagnostics: [],
          deferred_pages: [],
        },
      },
      liveUsage: { prompt_tokens: 0, completion_tokens: 0, calls: 0 },
      lastHeartbeatAt: Date.now(),
    });

    vi.spyOn(apiClient, "listRuntimeTasks").mockResolvedValue({
      tasks: [normalized],
      total: 1,
    });
    const retrySpy = vi.spyOn(apiClient, "retrySourcePages").mockResolvedValue({
      task_id: "task-retry-1",
      source_id: "27993a38444347599ef4b983b3df8c79",
      kb: "test20261125",
      mode: "retry_source",
      page_paths: [],
      task: normalized,
    });

    const user = userEvent.setup();
    renderWithQuery(<TaskDiagnosticsDrawer open={true} onOpenChange={vi.fn()} />);

    expect(screen.getByText(/140,224 in/)).toBeInTheDocument();
    expect(screen.getByText(/ModelDeadlineExceeded/)).toBeInTheDocument();
    expect(screen.getAllByText(/执行预算或时限已用尽/).length).toBeGreaterThanOrEqual(1);

    const retryButtons = screen.getAllByRole("button", { name: "重试文档" });
    await user.click(retryButtons[0]);
    expect(retrySpy).toHaveBeenCalledWith("27993a38444347599ef4b983b3df8c79", {
      kb: "test20261125",
      full_source: true,
    });
  });

  it("displays live 6-stage steps and updates in real time for a running task with empty results", async () => {
    const { normalizeRuntimeTask } = await import("../api/taskNormalizer");
    const runningRaw = {
      id: "aaaa1111bbbb2222cccc3333dddd4444",
      kb_dir: "/home/cloudyi/Documents/KB/test20261125",
      operation: "ImportFile",
      state: "running",
      stage: "indexing",
      stage_label: "建立长文索引",
      progress_label: "建立长文索引",
      total: 1,
      current_source: "/docs/glusterfs.pdf",
      current_source_name: "glusterfs.pdf",
      started_at: "2026-11-25T15:50:00Z",
      results: [],
      activities: [{ activity_id: "act-1", stage: "indexing", status: "started" }],
    };

    const normalized = normalizeRuntimeTask(runningRaw);
    expect(normalized.units).toHaveLength(1);
    expect(normalized.units[0].name).toBe("glusterfs.pdf");
    expect(normalized.units[0].status).toBe("RUNNING");
    expect(normalized.units[0].stage).toBe("indexing");
    expect(normalized.units[0].message).toBe("建立长文索引");

    useAppStore.setState({
      activeKb: "test20261125",
      activeTaskId: normalized.task_id,
      tasksById: { [normalized.task_id]: normalized },
      diagnosticsBySource: {},
      liveUsage: { prompt_tokens: 0, completion_tokens: 0, calls: 0 },
      lastHeartbeatAt: Date.now(),
    });

    vi.spyOn(apiClient, "listRuntimeTasks").mockResolvedValue({
      tasks: [normalized],
      total: 1,
    });

    renderWithQuery(<TaskDiagnosticsDrawer open={true} onOpenChange={vi.fn()} />);

    expect(screen.getByText("glusterfs.pdf")).toBeInTheDocument();
    expect(screen.getByText(/当前阶段：索引 · 建立长文索引/)).toBeInTheDocument();

    // Live SSE unit.stage + unit.page_completed + lowercase heartbeat advance the stepper cleanly
    act(() => {
      useAppStore.getState().applyRuntimeEvent({
        schema: "ultrakb.runtime.event.v1",
        seq: 101,
        ts: "2026-11-25T15:51:00Z",
        type: "unit.stage",
        kb_id: "test20261125",
        task_id: normalized.task_id,
        source_id: "unit-0",
        stage: "compiling_pages",
        status: "RUNNING",
        message: "生成知识",
        payload: { name: "glusterfs.pdf" },
      });
      useAppStore.getState().applyRuntimeEvent({
        schema: "ultrakb.runtime.event.v1",
        seq: 102,
        ts: "2026-11-25T15:51:05Z",
        type: "unit.page_completed",
        kb_id: "test20261125",
        task_id: normalized.task_id,
        source_id: "unit-0",
        stage: "compiling_pages",
        progress: { current: 4, total: 12, unit: "pages", percent: 33.33 },
      });
      useAppStore.getState().applyRuntimeEvent({
        schema: "ultrakb.runtime.event.v1",
        seq: 103,
        ts: "2026-11-25T15:51:15Z",
        type: "unit.heartbeat",
        kb_id: "test20261125",
        task_id: normalized.task_id,
        source_id: "unit-0",
        stage: "compiling_pages",
        status: "running",
        usage: { prompt_tokens: 9200, completion_tokens: 1800, calls: 5 },
      });
    });

    expect(await screen.findByText(/当前阶段：衍生页 · 生成知识/)).toBeInTheDocument();
    expect(screen.getByText(/4\/12 pages \(33%\)/)).toBeInTheDocument();
    expect(screen.getByText(/9,200 in/)).toBeInTheDocument();
  });
});
