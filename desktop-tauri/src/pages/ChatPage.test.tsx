import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError, apiClient } from "../api/client";
import { providersApi } from "../api/providersApi";
import { useAppStore } from "../store/useAppStore";
import { useChatStore } from "../store/useChatStore";
import { ChatPage } from "./ChatPage";

function renderChat() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ChatPage />
    </QueryClientProvider>,
  );
}

describe("ChatPage (Default Blue-White AI Home, Focus, Cold-Start & Error Recovery)", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useChatStore.getState().reset();
    useAppStore.setState({
      activeKb: "ai-papers",
      activeNav: "chat",
      activeChatSessionId: null,
      chatFocusContext: null,
      chatDraftPrompt: "",
      preferredValidationMode: "lenient",
      newKbModalOpen: false,
      themeMode: "light",
      theme: "light",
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

    vi.spyOn(apiClient, "getGlobalConfig").mockResolvedValue({
      model: "deepseek/deepseek-chat",
      language: "zh-CN",
      pageindex_threshold: 10000,
      pdf_short_max_pages: 15,
      office_timeout_seconds: 120,
      download_remote_assets: false,
      entity_types: ["Concept"],
      kb_root: "/home/user/Documents/UltraKB",
      kb_root_env_pinned: false,
      openai_api_base: "https://api.deepseek.com/v1",
      has_api_key: true,
    });

    vi.spyOn(providersApi, "listProviders").mockResolvedValue({
      active_provider: "deepseek",
      active_model: "deepseek-chat",
      effective_model: "deepseek/deepseek-chat",
      providers: [
        {
          id: "deepseek",
          display_name: "DeepSeek",
          declared: false,
          api_protocol: "openai-completions",
          base_url: "https://api.deepseek.com/v1",
          default_base_url: "https://api.deepseek.com/v1",
          key_required: true,
          has_api_key: true,
          masked_api_key: "sk-••••9999",
          models: [{ id: "deepseek-chat", name: "DeepSeek Chat", input_types: ["text"] }],
          active_model: "deepseek-chat",
          is_active: true,
          removable: true,
        },
      ],
      catalog: [],
      protocols: ["openai-completions"],
    });

    vi.spyOn(apiClient, "getKbConfig").mockResolvedValue({
      model: "deepseek/deepseek-chat",
      language: "zh-CN",
      pageindex_threshold: 10000,
      pdf_short_max_pages: 15,
      office_timeout_seconds: 120,
      download_remote_assets: false,
      entity_types: ["Concept"],
      openai_api_base: "https://api.deepseek.com/v1",
      has_api_key: true,
      sources: { model: "global" },
      global_values: {},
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

  it("renders hero welcome composer, streams answer with tool trace, and opens citation drawer with real snapshots", async () => {
    const user = userEvent.setup();

    vi.spyOn(apiClient, "streamChat").mockImplementation(async (_payload, handlers) => {
      handlers.onToolCall?.("search_wiki", '{"query":"FlashAttention"}');
      handlers.onDelta("FlashAttention-3 通过异步 Warp 流水线提升了 FP8 吞吐 [1]。");
      handlers.onFinal?.({
        session_id: "sess-101",
        answer: "FlashAttention-3 通过异步 Warp 流水线提升了 FP8 吞吐 [1]。",
        turn_count: 1,
        answer_outcome: "answered",
        citations: [
          {
            target: "sources/flash-attention-3.content.json",
            path: "sources/flash-attention-3.content.json",
            kind: "source",
            identity: "src-1",
            name: "FlashAttention-3.pdf",
            returned: true,
            publication_id: "pub-abc12345",
            storage_identity: { kb_id: "kb-1", generation: 1 },
            digest: "sha256-ok",
            view_id: "default",
          },
        ],
      });
    });
    vi.spyOn(apiClient, "verifyCitation").mockResolvedValue({
      kb: "ai-papers",
      content: "Verified excerpt from FlashAttention-3.",
      note: "已绑定生成时版本",
      assets: [],
    });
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

    // Clicking inline citation badge [1] slides open SourceVerificationDrawer with verified_read badge
    await user.click(screen.getByRole("button", { name: "核对出处 1" }));
    expect(screen.getByLabelText("原文核对与引文验证抽屉")).toBeInTheDocument();
    expect(await screen.findByText("已回读核验")).toBeInTheDocument();
  });

  it("passes structured focus field to streamChat without injecting [聚焦上下文：...] into user message", async () => {
    const user = userEvent.setup();
    useAppStore.setState({
      chatFocusContext: {
        id: "src-1",
        label: "FlashAttention-3.pdf",
        kind: "document",
      },
    });

    const streamSpy = vi.spyOn(apiClient, "streamChat").mockImplementation(async (_payload, handlers) => {
      handlers.onDelta("已聚焦该文档作答。");
      handlers.onFinal?.({ session_id: "sess-focus", answer: "已聚焦该文档作答。", turn_count: 1 });
    });

    renderChat();
    await screen.findByText(/已索引 1 篇资料/);

    const input = screen.getByLabelText("输入问题");
    await user.type(input, "总结 FP8 量化细节{Enter}");

    expect(streamSpy).toHaveBeenCalledTimes(1);
    const sentPayload = streamSpy.mock.calls[0][0];
    expect(sentPayload.message).toBe("总结 FP8 量化细节");
    expect(sentPayload.message).not.toContain("[聚焦上下文");
    expect(sentPayload.focus).toEqual({
      kind: "document",
      id: "src-1",
      label: "FlashAttention-3.pdf",
      source_id: "src-1",
      hash: "doc-1",
    });
  });

  it("shows zero-config Cold-Start 2-step guide card when activeKb or API key is missing", async () => {
    const user = userEvent.setup();
    useAppStore.setState({ activeKb: "" });
    vi.spyOn(apiClient, "getGlobalConfig").mockResolvedValue({
      model: "",
      language: "zh-CN",
      pageindex_threshold: 10000,
      pdf_short_max_pages: 15,
      office_timeout_seconds: 120,
      download_remote_assets: false,
      entity_types: ["Concept"],
      kb_root: "/home/user/Documents/UltraKB",
      kb_root_env_pinned: false,
      openai_api_base: null,
      has_api_key: false,
    });

    renderChat();

    const guide = await screen.findByTestId("cold-start-guide-card");
    expect(guide).toBeInTheDocument();
    expect(screen.getByText("选择本地文件夹创建 / 打开知识库")).toBeInTheDocument();
    expect(screen.getByText("配置模型 API Key 或本地 Ollama")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "选择本地文件夹" }));
    expect(useAppStore.getState().newKbModalOpen).toBe(true);

    await user.click(screen.getByRole("button", { name: /前往配置模型/ }));
    expect(useAppStore.getState().activeNav).toBe("settings");
  });

  it("displays friendly Chinese error banner with one-click settings recovery on 401 auth failure", async () => {
    const user = userEvent.setup();
    vi.spyOn(apiClient, "streamChat").mockRejectedValue(new ApiError(401, "Invalid API key"));

    renderChat();
    await screen.findByText(/已索引 1 篇资料/);

    const input = screen.getByLabelText("输入问题");
    await user.type(input, "测试鉴权错误恢复{Enter}");

    expect(await screen.findByText("模型鉴权失败或尚未配置 API Key")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "前往模型设置" }));
    expect(useAppStore.getState().activeNav).toBe("settings");
  });

  it("shows live running status while streaming and inline WAL recovery action on StorageFormatError", async () => {
    const user = userEvent.setup();
    let releaseStream!: () => void;

    vi.spyOn(apiClient, "streamChat").mockImplementationOnce(async (_payload, handlers) => {
      handlers.onStage?.("preparing");
      await new Promise<void>((resolve) => {
        releaseStream = resolve;
      });
      throw new ApiError(
        0,
        "StorageFormatError: Active WAL coordination is missing; restore a verified backup",
        "StorageFormatError",
      );
    });

    renderChat();
    await screen.findByText(/已索引 1 篇资料/);

    const input = screen.getByLabelText("输入问题");
    await user.type(input, "检测 WAL 错误恢复{Enter}");

    // Live DeepSeek-Harness-style running status strip is visible while waiting
    expect(await screen.findByTestId("chat-running-status")).toBeInTheDocument();
    expect(screen.getByText(/正在准备会话与知识上下文/)).toBeInTheDocument();

    releaseStream();

    // Inline TurnErrorRow surfaces the real root cause and 1-click KB repair button
    expect(
      await screen.findByText("知识库存储协调文件缺失，需要安全恢复"),
    ).toBeInTheDocument();
    expect(screen.getByText(/Active WAL coordination is missing/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "一键体检并恢复" }));
    expect(useAppStore.getState().kbRepairOpen).toBe(true);
  });

  it("keeps streaming answer alive when switching away to another space and remounting ChatPage", async () => {
    const user = userEvent.setup();
    let emitRemaining!: () => void;
    let aborted = false;

    vi.spyOn(apiClient, "streamChat").mockImplementationOnce(async (_payload, handlers) => {
      handlers.signal?.addEventListener("abort", () => {
        aborted = true;
      });
      handlers.onStart?.("sess-bg-1");
      handlers.onDelta("前半段回答，");
      await new Promise<void>((resolve) => {
        emitRemaining = resolve;
      });
      handlers.onDelta("切换页面期间继续生成的后半段。");
      handlers.onFinal?.({
        session_id: "sess-bg-1",
        answer: "前半段回答，切换页面期间继续生成的后半段。",
        turn_count: 1,
        answer_outcome: "answered",
      });
    });

    const first = renderChat();
    await screen.findByText(/已索引 1 篇资料/);

    const input = screen.getByLabelText("输入问题");
    await user.type(input, "切页面会不会断掉？{Enter}");
    expect(await screen.findByText(/前半段回答，/)).toBeInTheDocument();

    // User switches to Knowledge Space / Studio -> ChatPage unmounts
    act(() => {
      useAppStore.getState().setActiveNav("wiki");
    });
    first.unmount();

    // Backend continues delivering tokens while ChatPage is unmounted
    await act(async () => {
      emitRemaining();
      await Promise.resolve();
    });
    expect(aborted).toBe(false);

    // User returns to Chat -> full answer is preserved without interruption
    act(() => {
      useAppStore.getState().setActiveNav("chat");
    });
    renderChat();
    expect(await screen.findByText(/前半段回答，切换页面期间继续生成的后半段。/)).toBeInTheDocument();
  });

  it("allows starting a second parallel conversation while the first keeps streaming in background", async () => {
    const user = userEvent.setup();
    let finishFirst!: () => void;
    let firstAborted = false;

    vi.spyOn(apiClient, "streamChat")
      .mockImplementationOnce(async (_payload, handlers) => {
        handlers.signal?.addEventListener("abort", () => {
          firstAborted = true;
        });
        handlers.onStart?.("sess-parallel-a");
        handlers.onDelta("对话 A 正在流式输出...");
        await new Promise<void>((resolve) => {
          finishFirst = resolve;
        });
        handlers.onDelta("对话 A 完整结论。");
        handlers.onFinal?.({
          session_id: "sess-parallel-a",
          answer: "对话 A 正在流式输出...对话 A 完整结论。",
          turn_count: 1,
          answer_outcome: "answered",
        });
      })
      .mockImplementationOnce(async (_payload, handlers) => {
        handlers.onStart?.("sess-parallel-b");
        handlers.onDelta("对话 B 独立并行回答完成。");
        handlers.onFinal?.({
          session_id: "sess-parallel-b",
          answer: "对话 B 独立并行回答完成。",
          turn_count: 1,
          answer_outcome: "answered",
        });
      });

    renderChat();
    await screen.findByText(/已索引 1 篇资料/);

    // Start conversation A
    await user.type(screen.getByLabelText("输入问题"), "并行问题 A{Enter}");
    expect(await screen.findByText(/对话 A 正在流式输出/)).toBeInTheDocument();

    // Click "+ 新建对话" while A is still running -> opens blank chat B without aborting A
    act(() => {
      useAppStore.getState().startNewChat();
    });
    expect(firstAborted).toBe(false);
    expect(
      await screen.findByRole("heading", { name: /问点什么，或直接拖入文档构建知识库/ }),
    ).toBeInTheDocument();

    // Send prompt in conversation B in parallel
    await user.type(screen.getByLabelText("输入问题"), "并行问题 B{Enter}");
    expect(await screen.findByText(/对话 B 独立并行回答完成/)).toBeInTheDocument();
    expect(useAppStore.getState().activeChatSessionId).toBe("sess-parallel-b");

    // Let conversation A finish in background -> must not hijack active view from B
    await act(async () => {
      finishFirst();
      await Promise.resolve();
    });
    expect(useAppStore.getState().activeChatSessionId).toBe("sess-parallel-b");
    expect(screen.getByText(/对话 B 独立并行回答完成/)).toBeInTheDocument();

    // Switch back to conversation A -> full streamed answer is intact
    act(() => {
      useAppStore.getState().setActiveChatSessionId("sess-parallel-a");
    });
    expect(await screen.findByText(/对话 A 正在流式输出...对话 A 完整结论。/)).toBeInTheDocument();
  });

  it("lets user switch answer style in ChatComposer and sends answer_style with streamChat", async () => {
    const user = userEvent.setup();
    const patchSpy = vi.spyOn(apiClient, "patchKbConfig").mockResolvedValue({} as never);
    const streamSpy = vi.spyOn(apiClient, "streamChat").mockImplementationOnce(async (_p, h) => {
      h.onStart?.("sess-style-1");
      h.onDelta("精炼直给回答。");
      h.onFinal?.({ session_id: "sess-style-1", answer: "精炼直给回答。", turn_count: 1 });
    });

    renderChat();
    await screen.findByText(/已索引 1 篇资料/);

    await user.click(screen.getByRole("button", { name: "回答风格：自然顾问" }));
    await user.click(screen.getByRole("option", { name: /精炼直给/ }));

    expect(patchSpy).toHaveBeenCalledWith({
      kb: "ai-papers",
      config: { answer_style: "concise" },
    });

    await user.type(screen.getByLabelText("输入问题"), "用一句话总结{Enter}");
    expect(streamSpy).toHaveBeenCalledTimes(1);
    expect(streamSpy.mock.calls[0][0].answer_style).toBe("concise");
  });
});
