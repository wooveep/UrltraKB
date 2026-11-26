import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError, apiClient } from "../api/client";
import { useAppStore } from "../store/useAppStore";
import { LintPage } from "./LintPage";

describe("LintPage error handling and recovery", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useAppStore.setState({
      activeKb: "legacy-kb",
      activeNav: "lint",
      kbRepairOpen: false,
      connection: {
        baseUrl: "http://127.0.0.1:8765",
        token: "tok",
        port: 8765,
        pid: 1,
        version: "2.0.0",
        devMode: true,
        online: true,
      },
    });
  });

  it("renders friendly Chinese WAL recovery card and opens repair dialog on click", async () => {
    const user = userEvent.setup();
    vi.spyOn(apiClient, "runLint").mockRejectedValue(
      new ApiError(
        503,
        "StorageFormatError: Active WAL coordination is missing; restore a verified backup into a new directory",
      ),
    );

    render(<LintPage />);

    await user.click(screen.getByRole("button", { name: "扫描体检" }));

    const alert = await screen.findByTestId("lint-error-banner");
    expect(alert).toHaveAttribute("role", "alert");
    expect(alert).toHaveTextContent("知识库存储协调文件缺失，需要安全恢复");

    await user.click(screen.getByRole("button", { name: "一键体检并恢复" }));
    expect(useAppStore.getState().kbRepairOpen).toBe(true);
  });

  it("clears previous lint error when switching active knowledge base", async () => {
    const user = userEvent.setup();
    vi.spyOn(apiClient, "runLint").mockRejectedValue(
      new ApiError(503, "StorageFormatError: Active WAL coordination is missing"),
    );

    const { rerender } = render(<LintPage />);
    await user.click(screen.getByRole("button", { name: "扫描体检" }));
    expect(await screen.findByTestId("lint-error-banner")).toBeInTheDocument();

    act(() => {
      useAppStore.setState({ activeKb: "healthy-kb" });
    });
    rerender(<LintPage />);
    expect(screen.queryByTestId("lint-error-banner")).not.toBeInTheDocument();
  });
});
