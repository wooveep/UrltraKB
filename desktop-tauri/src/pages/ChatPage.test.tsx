import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { apiClient } from "../api/client";
import { useAppStore } from "../store/useAppStore";
import { ChatPage } from "./ChatPage";

function renderChat() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ChatPage />
    </QueryClientProvider>,
  );
}

describe("ChatPage (Default Blue-White AI Home)", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useAppStore.setState({
      activeKb: "ai-papers",
      activeNav: "chat",
      activeChatSessionId: null,
      chatFocusContext: null,
      chatDraftPrompt: "",
      preferredValidationMode: "lenient",
      themeMode: "light",
      theme: "light",
    });

    vi.spyOn(apiClient, "listDocuments").mockResolvedValue({
      documents: [
        {
          hash: "doc-1",
          source_id: "src-1",
          name: "FlashAttention-3.pdf",
          type: "pdf",
          display_type: "PDF",
          pages: 24,
          status: "SUCCEEDED",
        },
      ],
      document_count: 1,
      summaries: ["flash-attention-3"],
      concepts: ["kv-cache", "paged-attention"],
      entities: [],
      reports: [],
    });
  });

  it("renders hero welcome composer, streams answer with tool trace, and opens citation drawer", async () => {
    const user = userEvent.setup();

    vi.spyOn(apiClient, "streamChat").mockImplementation(async (_payload, handlers) => {
      handlers.onToolCall?.("search_wiki", '{"query":"FlashAttention"}');
      handlers.onDelta("FlashAttention-3 通过异步 Warp 流水线提升了 FP8 吞吐 [1]。");
      handlers.onFinal?.({
        session_id: "sess-101",
        answer: "FlashAttention-3 通过异步 Warp 流水线提升了 FP8 吞吐 [1]。",
        turn_count: 1,
        answer_outcome: "answered",
      });
    });
    vi.spyOn(apiClient, "extractCitations").mockResolvedValue({ targets: [] });
    vi.spyOn(apiClient, "readDocumentSource").mockResolvedValue({
      hash: "doc-1",
      name: "FlashAttention-3.pdf",
      doc_name: "FlashAttention-3.pdf",
      type: "pdf",
      format: "pdf",
      content: "Page 1: FlashAttention-3 achieves 75% H100 utilization with FP8.",
      pages: 24,
    });

    renderChat();

    expect(
      screen.getByRole("heading", { name: /问点什么，或直接拖入文档构建知识库/ }),
    ).toBeInTheDocument();
    expect(await screen.findByText(/已索引 1 篇资料/)).toBeInTheDocument();

    const input = screen.getByLabelText("输入问题");
    await user.type(input, "FlashAttention-3 有哪些核心优化？{Enter}");

    expect(await screen.findByText(/FlashAttention-3 通过异步 Warp 流水线/)).toBeInTheDocument();
    expect(screen.getByText(/思考与检索轨迹/)).toBeInTheDocument();
    expect(screen.getByText("证据充分")).toBeInTheDocument();

    // Clicking inline citation badge [1] slides open SourceVerificationDrawer
    await user.click(screen.getByRole("button", { name: "核对出处 1" }));
    expect(screen.getByLabelText("原文核对与引文验证抽屉")).toBeInTheDocument();
  });
});
