import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { apiClient } from "../api/client";
import type { CitationReference } from "../api/types";
import {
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

    renderDrawer({ anchorCitations: snapshots });

    await waitFor(() => {
      expect(verifySpy).toHaveBeenCalledTimes(1);
    });
    // Should NOT fall back to extractCitations when real snapshots exist
    expect(extractSpy).not.toHaveBeenCalled();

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
});
