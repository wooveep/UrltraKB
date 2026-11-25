import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { apiClient } from "../api/client";
import { providersApi } from "../api/providersApi";
import { FALLBACK_CATALOG } from "../components/settings/providerCatalog";
import { useAppStore } from "../store/useAppStore";
import { SettingsPage } from "./SettingsPage";

function renderSettings() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SettingsPage />
    </QueryClientProvider>,
  );
}

describe("SettingsPage (DeepSeek-Harness-Inspired Model Provider Flow)", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useAppStore.setState({
      activeKb: "ai-papers",
      themeMode: "light",
      theme: "light",
    });

    vi.spyOn(apiClient, "getGlobalConfig").mockResolvedValue({
      model: "openai/gpt-4.1-mini",
      language: "zh-CN",
      pageindex_threshold: 10000,
      pdf_short_max_pages: 15,
      office_timeout_seconds: 120,
      download_remote_assets: false,
      entity_types: ["Concept", "Work"],
      kb_root: "/data/kb",
      kb_root_env_pinned: false,
      openai_api_base: "https://api.openai.com/v1",
      has_api_key: true,
    });
    vi.spyOn(apiClient, "getKbConfig").mockResolvedValue({
      model: "openai/gpt-4.1-mini",
      language: "zh-CN",
      pageindex_threshold: 10000,
      pdf_short_max_pages: 15,
      office_timeout_seconds: 120,
      download_remote_assets: false,
      entity_types: ["Concept", "Work"],
      openai_api_base: "https://api.openai.com/v1",
      has_api_key: true,
      sources: { model: "global", language: "default" },
      global_values: {},
    });
    vi.spyOn(providersApi, "listProviders").mockResolvedValue({
      active_provider: "openai",
      active_model: "gpt-4.1-mini",
      effective_model: "openai/gpt-4.1-mini",
      providers: [
        {
          id: "openai",
          display_name: "OpenAI",
          declared: false,
          api_protocol: "openai-completions",
          base_url: "https://api.openai.com/v1",
          default_base_url: "https://api.openai.com/v1",
          key_required: true,
          has_api_key: true,
          masked_api_key: "sk-••••1234",
          models: [
            {
              id: "gpt-4.1-mini",
              name: "GPT-4.1 mini",
              context_window: 1000000,
              max_tokens: 32768,
              input_types: ["text", "image"],
            },
          ],
          active_model: "gpt-4.1-mini",
          is_active: true,
          removable: true,
        },
      ],
      catalog: FALLBACK_CATALOG,
      protocols: [
        "openai-completions",
        "openai-responses",
        "anthropic-messages",
        "google-generative-ai",
      ],
    });
    vi.spyOn(apiClient, "getValidationSettings").mockResolvedValue({
      kb: "ai-papers",
      mode: "lenient",
      source: "global",
      policy: {
        mode: "lenient",
        allow_partial_publish: true,
        enable_llm_link_disambiguation: false,
        conservative_context_window: 32000,
        input_changed_retries: 1,
      },
    });
    vi.spyOn(apiClient, "listParserProviders").mockResolvedValue({
      kb: "ai-papers",
      active_provider: "builtin_light",
      providers: [],
    });
    vi.spyOn(apiClient, "getWatchStatus").mockResolvedValue({
      kb: "ai-papers",
      active: false,
      counters: {},
      recent_events: [],
    });
  });

  it("adds a custom model API via the 2-mode segmented card, tests unsaved draft, and creates provider", async () => {
    const user = userEvent.setup();
    const testSpy = vi.spyOn(apiClient, "testModelConnection").mockResolvedValue({
      kb: "ai-papers",
      state: "passed",
      model: "openai/deepseek-v4.1-flash-1017",
      message: "OCloud 响应正常",
      sources: {},
      capabilities: ["chat"],
    });
    const upsertSpy = vi.spyOn(providersApi, "upsertProvider").mockResolvedValue({
      active_provider: "ocloud-gw",
      active_model: "deepseek-v4.1-flash-1017",
      effective_model: "openai/deepseek-v4.1-flash-1017",
      providers: [],
      catalog: FALLBACK_CATALOG,
      protocols: ["openai-completions"],
    });

    renderSettings();

    // Configured provider row with green dot and honest 0600 copy
    expect(await screen.findByText("OpenAI")).toBeInTheDocument();
    expect(screen.getByText(/本地仅当前用户可读 \(0600\)，接口永不回传明文/)).toBeInTheDocument();

    // Open unified Add Provider card -> switch to Custom Model API tab
    await user.click(screen.getByTestId("add-provider-button"));
    expect(screen.getByTestId("add-provider-card")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "自定义模型 API" }));

    const customPanel = screen.getByRole("tabpanel", { name: "自定义模型 API" });
    const panel = within(customPanel);

    // Fill custom provider fields
    await user.type(panel.getByLabelText("Provider ID"), "ocloud-gw");
    await user.type(panel.getByLabelText("显示名称"), "OCloud 网关");
    await user.type(panel.getByLabelText("API 地址"), "https://api.test.ocloudmodel.com/v1");
    await user.type(panel.getByLabelText("自定义提供商 API 密钥"), "sk-draft-test-001");

    // Switching back to Catalog and returning to Custom preserves the draft!
    await user.click(screen.getByRole("tab", { name: "第三方模型提供商" }));
    await user.click(screen.getByRole("tab", { name: "自定义模型 API" }));
    expect(panel.getByLabelText("Provider ID")).toHaveValue("ocloud-gw");

    // Gate hint asks for at least one model
    expect(panel.getByText(/自定义模型 API 至少需要一个模型/)).toBeInTheDocument();

    // Add a model row manually
    await user.click(panel.getByRole("button", { name: "添加模型" }));
    await user.type(panel.getByLabelText("模型 ID 1"), "deepseek-v4.1-flash-1017");

    // Test unsaved draft connection directly
    await user.click(panel.getByRole("button", { name: "测试连接" }));
    expect(testSpy).toHaveBeenCalledWith({
      kb: "ai-papers",
      model: "openai/deepseek-v4.1-flash-1017",
      api_key: "sk-draft-test-001",
      api_base: "https://api.test.ocloudmodel.com/v1",
    });
    expect(await panel.findByText(/连接畅通：OCloud 响应正常/)).toBeInTheDocument();

    // Create provider
    await user.click(panel.getByRole("button", { name: "创建提供商" }));
    expect(upsertSpy).toHaveBeenCalledWith(
      "ocloud-gw",
      expect.objectContaining({
        display_name: "OCloud 网关",
        declared: true,
        api_protocol: "openai-completions",
        base_url: "https://api.test.ocloudmodel.com/v1",
        api_key: "sk-draft-test-001",
        active_model: "deepseek-v4.1-flash-1017",
        set_active: true,
      }),
    );
  });

  it("switches across validation comparison cards, parser providers, and 3-state appearance cards", async () => {
    const user = userEvent.setup();
    renderSettings();

    await user.click(screen.getByRole("button", { name: /导入与容错/ }));
    expect(screen.getByText("智能容错")).toBeInTheDocument();
    expect(screen.getByText("严格审计")).toBeInTheDocument();
    expect(screen.getByText("长文档导入性能与并发控制")).toBeInTheDocument();

    const updateValSpy = vi.spyOn(apiClient, "updateValidationSettings").mockResolvedValue({
      kb: "ai-papers",
      mode: "lenient",
      source: "kb",
      policy: {
        mode: "lenient",
        allow_partial_publish: true,
        enable_llm_link_disambiguation: false,
        conservative_context_window: 32000,
        input_changed_retries: 1,
      },
    });
    const patchKbSpy = vi.spyOn(apiClient, "patchKbConfig").mockResolvedValue({
      model: "openai/gpt-4.1-mini",
      language: "zh-CN",
      pageindex_threshold: 10000,
      pdf_short_max_pages: 15,
      office_timeout_seconds: 120,
      download_remote_assets: false,
      entity_types: ["Concept", "Work"],
      openai_api_base: "https://api.openai.com/v1",
      has_api_key: true,
      sources: {},
      global_values: {},
    });

    await user.click(screen.getByRole("button", { name: /极速预览编译/ }));
    await user.click(screen.getByRole("tab", { name: /高速 \(10\)/ }));
    await user.click(screen.getByRole("tab", { name: /低推理加速/ }));
    await user.click(screen.getByRole("button", { name: "保存设置" }));

    expect(updateValSpy).toHaveBeenCalled();
    expect(patchKbSpy).toHaveBeenCalledWith({
      kb: "ai-papers",
      config: expect.objectContaining({
        compile_profile: "fast",
        compile_concurrency: 10,
        document_summary_concurrency: 6,
        index_reasoning_effort: "low",
        model_policy: { concurrency: 10 },
      }),
    });

    const updateParserSpy = vi.spyOn(apiClient, "updateParserProviders").mockResolvedValue({
      kb: "ai-papers",
      active_provider: "docling_local",
      providers: [],
    });

    await user.click(screen.getByRole("button", { name: /文档解析器/ }));
    expect(screen.getByText(/内置轻量解析器/)).toBeInTheDocument();
    expect(screen.getByText(/本地 Docling/)).toBeInTheDocument();
    expect(screen.getByText(/本地 RapidOCR/)).toBeInTheDocument();

    // Clicking "设为首选" on local Docling persists the active parser provider
    const activateBtns = screen.getAllByRole("button", { name: "设为首选" });
    await user.click(activateBtns[1]);
    expect(updateParserSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        kb: "ai-papers",
        parser_provider: "docling_local",
      }),
    );

    await user.click(screen.getByRole("button", { name: /知识库与外观/ }));
    await user.click(screen.getByRole("button", { name: /深邃午夜蓝/ }));
    expect(useAppStore.getState().themeMode).toBe("dark");
    expect(useAppStore.getState().theme).toBe("dark");
  });
});
