import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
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
    });

    await user.click(screen.getByRole("button", { name: "关闭任务与诊断抽屉" }));
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });
});
