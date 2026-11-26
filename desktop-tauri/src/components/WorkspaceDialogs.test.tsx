import { useState } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import { WorkspaceDialogs } from "./WorkspaceDialogs";

afterEach(() => vi.restoreAllMocks());

it("diagnoses and repairs the selected unregistered KB after its open fails", async () => {
  const external = "/libraries/unregistered";
  const init = vi.spyOn(apiClient, "initKb")
    .mockRejectedValueOnce(new Error("Active WAL coordination is missing"))
    .mockResolvedValueOnce({ kb: "external", created: false, message: "opened", upgraded_from: 41 });
  const diagnose = vi.spyOn(apiClient, "diagnoseKb").mockResolvedValue({
    kb_dir: external,
    healthy: false,
    needs_repair: true,
    db_exists: true,
    wal_exists: true,
    shm_exists: false,
    missing_wal_shm: true,
    recoverable_wal_shm: true,
    symlink_violation: false,
    repair_marker_present: false,
    journals: [],
    pages_count: 2,
    issues: ["缺少 SHM"],
    guidance: [],
  });
  const recover = vi.spyOn(apiClient, "recoverKb").mockResolvedValue({
    kb_dir: external, recovered: true, wal_shm_rebuilt: true, messages: ["已重建 SHM"], issues: [],
  });

  function Dialogs() {
    const [creating, setCreating] = useState(true);
    const [repair, setRepair] = useState(false);
    return (
      <WorkspaceDialogs
        activeKb="other-kb"
        newKbOpen={creating}
        onNewKbOpenChange={setCreating}
        initialKbName="external"
        initialKbPath={external}
        repairOpen={repair}
        onRepairOpenChange={setRepair}
        onRefreshKbs={() => {}}
      />
    );
  }

  const user = userEvent.setup();
  render(<Dialogs />);
  await user.click(screen.getByRole("button", { name: "确认创建并切换" }));
  await user.click(await screen.findByRole("button", { name: "诊断此知识库目录" }));
  expect(await screen.findByText("缺少 SHM")).toBeInTheDocument();
  expect(diagnose).toHaveBeenCalledExactlyOnceWith({ path: external });
  await user.click(screen.getByRole("button", { name: "一键安全恢复" }));
  expect(await screen.findByText("已重建 SHM")).toBeInTheDocument();
  expect(recover).toHaveBeenCalledExactlyOnceWith({
    path: external, rebuild_wal_shm: true, run_repair: true,
  });
  await user.click(screen.getByRole("button", { name: "关闭" }));
  expect(screen.getByLabelText("本地存放目录")).toHaveValue(external);
  await user.click(screen.getByRole("button", { name: "确认创建并切换" }));
  await waitFor(() => expect(init).toHaveBeenCalledTimes(2));
  expect(init).toHaveBeenLastCalledWith({ kb: "external", path: external, open_existing: true });
});
