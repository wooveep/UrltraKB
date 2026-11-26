import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { apiClient } from "./api/client";
import type { KbOpenResponse } from "./api/types";
import type { LayoutShellProps } from "./components/LayoutShell";
import { useAppStore } from "./store/useAppStore";

vi.mock("./api/events", async (load) => ({
  ...await load<typeof import("./api/events")>(),
  RuntimeEventStream: class {
    start() {}
    stop() {}
    triggerReconnect() {}
  },
}));

vi.mock("./components/LayoutShell", () => ({
  LayoutShell: ({ kbs, children }: LayoutShellProps) => (
    <>
      {kbs.map(({ name, path, storage_identity }) => (
        <button key={name} onClick={() => void useAppStore.getState().openKb(name, path, storage_identity)}>
          {name}
        </button>
      ))}
      {children}
    </>
  ),
}));

vi.mock("./pages/ChatPage", () => ({
  ChatPage: () => {
    const activeKb = useAppStore((state) => state.activeKb);
    const [draft, setDraft] = useState("");
    return (
      <div>
        {activeKb ? `工作区 ${activeKb}` : "选择知识库"}
        <input aria-label="工作区草稿" value={draft} onChange={(e) => setDraft(e.target.value)} />
      </div>
    );
  },
}));

function opened(kb: string, upgradedFrom: number | null = null): KbOpenResponse {
  return { kb, schema_version: 42, upgraded_from: upgradedFrom };
}

const olderIdentity = { kb_id: "older-storage-id", generation: "older-generation" };

function pendingOpen() {
  let complete!: (result: KbOpenResponse) => void;
  const response = new Promise<KbOpenResponse>((resolve) => { complete = resolve; });
  return { response, complete };
}

describe("desktop knowledge base opening", () => {
  beforeEach(() => {
    useAppStore.setState({ activeKb: "", kbOpening: null, activeNav: "chat", toasts: [] });
    vi.spyOn(apiClient, "ensureConnection").mockResolvedValue({
      online: true, baseUrl: "http://127.0.0.1:4000", token: "fake-token",
      port: 4000, pid: 1, version: "2.0.0", devMode: true,
    });
    vi.spyOn(apiClient, "listKbs").mockResolvedValue({
      root: "/kb",
      knowledge_bases: [
        { name: "older", path: "/kb/older", has_raw: true, document_count: 2, storage_identity: olderIdentity },
        { name: "current", path: "/kb/current", has_raw: true, document_count: 3 },
      ],
    });
  });

  afterEach(() => vi.restoreAllMocks());

  it("waits for the default KB to finish migrating before loading its workspace", async () => {
    const request = pendingOpen();
    const open = vi.spyOn(apiClient, "openKb").mockReturnValueOnce(request.response);
    render(<App />);

    expect(await screen.findByRole("status")).toHaveTextContent("正在打开知识库「older」");
    expect(open).toHaveBeenCalledExactlyOnceWith("older", "/kb/older", olderIdentity);
    expect(useAppStore.getState().activeKb).toBe("");
    expect(screen.queryByText("工作区 older")).not.toBeInTheDocument();

    await act(() => request.complete(opened("older", 41)));
    expect(await screen.findByText("工作区 older")).toBeInTheDocument();
    expect(screen.getByText("知识库已升级至 v42")).toBeInTheDocument();
  });

  it("shows a failed migration and opens the KB after an explicit retry", async () => {
    const open = vi.spyOn(apiClient, "openKb")
      .mockRejectedValueOnce(new Error("知识库文件暂时不可写"))
      .mockResolvedValueOnce(opened("older", 41));
    render(<App />);

    expect(await screen.findByText("知识库文件暂时不可写")).toBeInTheDocument();
    expect(open).toHaveBeenCalledExactlyOnceWith("older", "/kb/older", olderIdentity);
    expect(useAppStore.getState().activeKb).toBe("");
    fireEvent.click(screen.getByRole("button", { name: "重试打开" }));

    expect(await screen.findByText("工作区 older")).toBeInTheDocument();
    expect(open).toHaveBeenCalledTimes(2);
    expect(open).toHaveBeenLastCalledWith("older", "/kb/older", olderIdentity);
  });

  it("keeps a later selection when an earlier upgrade completes afterward", async () => {
    const request = pendingOpen();
    vi.spyOn(apiClient, "openKb")
      .mockReturnValueOnce(request.response)
      .mockResolvedValueOnce(opened("current"));
    render(<App />);

    await waitFor(() => expect(useAppStore.getState().kbOpening?.kb).toBe("older"));
    fireEvent.click(screen.getByRole("button", { name: "current" }));
    expect(await screen.findByText("工作区 current")).toBeInTheDocument();

    await act(() => request.complete(opened("older", 41)));
    expect(useAppStore.getState().activeKb).toBe("current");
    expect(screen.queryByText("工作区 older")).not.toBeInTheDocument();
  });

  it("preserves the active workspace draft when opening another KB fails", async () => {
    useAppStore.getState().setActiveKb("current");
    vi.spyOn(apiClient, "openKb").mockRejectedValueOnce(new Error("迁移失败"));
    render(<App />);
    fireEvent.change(screen.getByRole("textbox", { name: "工作区草稿" }), {
      target: { value: "保留原来的草稿" },
    });
    fireEvent.click(await screen.findByRole("button", { name: "older" }));
    expect(await screen.findByText("迁移失败")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "工作区草稿" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "返回当前知识库" }));
    expect(screen.getByRole("textbox", { name: "工作区草稿" })).toHaveValue("保留原来的草稿");
  });
});
