import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { apiClient } from "../api/client";
import type { CitationReference, CitationVerifyResponse } from "../api/types";
import {
  extractPageHints,
  formatSourcePageText,
  resolveCitationStatus,
  SourceVerificationDrawer,
} from "./SourceVerificationDrawer";

function renderDrawer(props: Partial<React.ComponentProps<typeof SourceVerificationDrawer>> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SourceVerificationDrawer
        activeKb="ai-papers"
        documents={[]}
        selectedDoc={null}
        onSelectDoc={vi.fn()}
        sourcePage={1}
        onSourcePageChange={vi.fn()}
        anchorMessageId="a-1"
        anchorMessageContent="See [[summaries/flash-attention]] and [[concepts/kv-cache]]."
        selectedCitationIndex={null}
        onScrollBackToAnswer={vi.fn()}
        onClose={vi.fn()}
        {...props}
      />
    </QueryClientProvider>,
  );
}

describe("SourceVerificationDrawer (Real Citation Snapshots & Honest 3-State Badges)", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("maps 3 honest citation verification states without false green badges", () => {
    expect(resolveCitationStatus({ returned: true, historical_unknown: false })).toMatchObject({
      tier: "verified_read",
      label: "已回读核验",
      tone: "repaired",
    });

    expect(resolveCitationStatus({ returned: false, historical_unknown: false })).toMatchObject({
      tier: "mentioned_only",
      label: "仅提及未回读",
      tone: "accent",
    });

    expect(resolveCitationStatus({ returned: false, historical_unknown: true })).toMatchObject({
      tier: "historical_live",
      label: "实时快照（未绑定生成时版本）",
      tone: "warning",
    });
  });

  it("verifies real snapshot citations with exact publication_id/digest and distinguishes returned vs mentioned-only", async () => {
    const user = userEvent.setup();
    const verifySpy = vi.spyOn(apiClient, "verifyCitation").mockResolvedValue({
      kb: "ai-papers",
      content: "Bound snapshot content from page 4.",
      note: "已锁定生成时快照版本",
      assets: [],
    });
    const extractSpy = vi.spyOn(apiClient, "extractCitations");
    const livePageSpy = vi.spyOn(apiClient, "readDocumentSource");
    const snapshotPageSpy = vi.spyOn(apiClient, "readCitationPage").mockResolvedValue({
      hash: "historical-source",
      name: "FlashAttention-3.pdf",
      doc_name: "FlashAttention-3.pdf",
      type: "pdf",
      format: "markdown",
      content: "Historical PDF page text",
      pages: 6,
    });

    const snapshots: CitationReference[] = [
      {
        target: "sources/flash-attention.content.json",
        path: "sources/flash-attention.content.json",
        kind: "source",
        identity: "src-fa3",
        name: "FlashAttention-3.pdf",
        returned: true,
        view_id: "default",
        publication_id: "pub-20261125-aaaa",
        storage_identity: { kb_id: "kb-uuid-1", generation: "gen_7" },
        digest: "sha256-deadbeef",
        locations: [{ pages: [4, 5] }],
      },
      {
        target: "concepts/kv-cache",
        path: "concepts/kv-cache.md",
        kind: "reference",
        identity: "concepts/kv-cache.md",
        name: "kv-cache.md",
        returned: false,
        view_id: "default",
        publication_id: "pub-20261125-aaaa",
        storage_identity: { kb_id: "kb-uuid-1", generation: "gen_7" },
        digest: "sha256-cafebabe",
      },
    ];

    renderDrawer({
      anchorCitations: snapshots, sourcePage: 4,
      selectedDoc: { hash: "newer", name: "FlashAttention-3.pdf", type: "pdf", display_type: "PDF" },
    });

    await waitFor(() => {
      expect(verifySpy).toHaveBeenCalledTimes(1);
    });
    // Should NOT fall back to extractCitations when real snapshots exist
    expect(extractSpy).not.toHaveBeenCalled();
    expect(await screen.findByText("Historical PDF page text")).toBeInTheDocument();
    expect(screen.getByText(/生成时快照 · FlashAttention-3\.pdf/)).toBeInTheDocument();
    expect(livePageSpy).not.toHaveBeenCalled();
    expect(snapshotPageSpy).toHaveBeenCalledWith({
      kb: "ai-papers",
      page: 4,
      reference: expect.objectContaining({ publication_id: "pub-20261125-aaaa" }),
    });

    expect(verifySpy).toHaveBeenCalledWith({
      kb: "ai-papers",
      historical_unknown: false,
      reference: expect.objectContaining({
        path: "sources/flash-attention.content.json",
        publication_id: "pub-20261125-aaaa",
        storage_identity: { kb_id: "kb-uuid-1", generation: "gen_7" },
        digest: "sha256-deadbeef",
        returned: true,
        locations: [{ pages: [4, 5] }],
        view_id: "default",
      }),
    });

    const badge1 = await screen.findByTestId("citation-status-badge");
    expect(badge1).toHaveTextContent("已回读核验");
    expect(badge1).toHaveAttribute("data-citation-tier", "verified_read");
    expect(screen.getByText(/定位：p\.4-5/)).toBeInTheDocument();

    // Switch to the second citation (`returned: false`) -> must show mist-blue "仅提及未回读" (NOT green)
    await user.click(screen.getByRole("button", { name: /\[2\] kv-cache\.md/ }));
    await waitFor(() => {
      expect(verifySpy).toHaveBeenCalledTimes(2);
    });
    const badge2 = await screen.findByTestId("citation-status-badge");
    expect(badge2).toHaveTextContent("仅提及未回读");
    expect(badge2).toHaveAttribute("data-citation-tier", "mentioned_only");
  });

  it("ignores earlier citation verification results after selecting a different citation", async () => {
    const user = userEvent.setup();
    let finishFirst!: (answer: CitationVerifyResponse) => void;
    const first = new Promise<CitationVerifyResponse>((resolve) => { finishFirst = resolve; });
    const result = (content: string) => ({ kb: "ai-papers", content, note: "snapshot", assets: [] });
    const verify = vi.spyOn(apiClient, "verifyCitation")
      .mockReturnValueOnce(first)
      .mockResolvedValueOnce(result("第二条引用的正文"));
    const references: CitationReference[] = ["one", "two"].map((name) => ({
      target: `concepts/${name}`, path: `concepts/${name}.md`, kind: "reference",
      identity: name, name, returned: false, view_id: "legacy",
    }));
    renderDrawer({ anchorCitations: references });
    await waitFor(() => expect(verify).toHaveBeenCalledTimes(1));
    await user.click(screen.getByRole("button", { name: "[2] two" }));
    expect(await screen.findByText("第二条引用的正文")).toBeInTheDocument();
    await act(() => finishFirst(result("第一条引用的正文")));
    expect(screen.queryByText("第一条引用的正文")).not.toBeInTheDocument();
    expect(screen.getByText("第二条引用的正文")).toBeInTheDocument();
  });

  it("falls back to historical_unknown amber badge only when legacy sessions lack citation snapshots", async () => {
    vi.spyOn(apiClient, "extractCitations").mockResolvedValue({
      targets: [{ target: "summaries/legacy", path: "summaries/legacy.md" }],
    });
    const verifySpy = vi.spyOn(apiClient, "verifyCitation").mockResolvedValue({
      kb: "ai-papers",
      content: "Live wiki content.",
      note: "当前知识库实时版本",
      assets: [],
    });

    renderDrawer({ anchorCitations: undefined });

    await waitFor(() => {
      expect(verifySpy).toHaveBeenCalledWith(
        expect.objectContaining({
          kb: "ai-papers",
          historical_unknown: true,
        }),
      );
    });

    const badge = await screen.findByTestId("citation-status-badge");
    expect(badge).toHaveTextContent("实时快照（未绑定生成时版本）");
    expect(badge).toHaveAttribute("data-citation-tier", "historical_live");
  });

  it("strips [Physical page N] markers and raw CAS image paths from source text", () => {
    const raw = [
      "[Physical page 1]",
      "images/57a6fb1e/8208b82e.png",
      "CNware WinSphere V9.4.0 产品白皮书",
      "",
      "",
      "",
      "![](images/57a6fb1e/9999aaaa.png)",
      "第二段正文内容",
    ].join("\n");

    expect(formatSourcePageText(raw)).toBe("CNware WinSphere V9.4.0 产品白皮书\n\n第二段正文内容");
  });

  it("extracts inline page hints and lets users jump directly to cited pages", async () => {
    const user = userEvent.setup();
    expect(extractPageHints("支持虚拟机热迁移（P13），并兼容异构纳管（第 20 页，P39-41）。")).toEqual([
      13, 20, 39, 41,
    ]);

    const onSelectDoc = vi.fn();
    const onSourcePageChange = vi.fn();
    vi.spyOn(apiClient, "extractCitations").mockResolvedValue({ targets: [] });

    renderDrawer({
      documents: [
        {
          hash: "doc-1",
          source_id: "src-1",
          name: "WinSphere.pdf",
          type: "pdf",
          display_type: "PDF",
          pages: 184,
          status: "completed",
        },
      ],
      selectedDoc: null,
      onSelectDoc,
      onSourcePageChange,
      anchorMessageContent: "详见内核架构（P13）与迁移章节（第 20 页）。",
      anchorCitations: [],
    });

    const hints = screen.getByTestId("source-page-hints");
    expect(hints).toHaveTextContent("P13");
    expect(hints).toHaveTextContent("P20");

    await user.click(screen.getByRole("button", { name: "P20" }));
    expect(onSelectDoc).toHaveBeenCalledWith(expect.objectContaining({ hash: "doc-1" }));
    expect(onSourcePageChange).toHaveBeenCalledWith(20);
  });

  it("shows a clear warning panel instead of empty state when a paused/unpublished document fails to load", async () => {
    vi.spyOn(apiClient, "extractCitations").mockResolvedValue({ targets: [] });
    vi.spyOn(apiClient, "readDocumentSource").mockRejectedValue(
      new Error("HTTP 404: Document source not found"),
    );

    renderDrawer({
      documents: [
        {
          hash: "doc-paused",
          source_id: "src-paused",
          name: "WinStack-最佳实践.pdf",
          type: "pdf",
          display_type: "PDF",
          pages: 33,
          status: "paused_required_body_gap",
          message: "Missing required body pages",
        },
      ],
      selectedDoc: {
        hash: "doc-paused",
        source_id: "src-paused",
        name: "WinStack-最佳实践.pdf",
        type: "pdf",
        display_type: "PDF",
        pages: 33,
        status: "paused_required_body_gap",
        message: "Missing required body pages",
      },
      anchorMessageContent: "",
      anchorCitations: [],
    });

    const panel = await screen.findByTestId("source-doc-unavailable");
    expect(panel).toHaveTextContent("当前文档暂无可预览原文");
    expect(panel).toHaveTextContent("paused_required_body_gap");
  });
});
