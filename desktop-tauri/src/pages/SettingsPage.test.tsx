import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { apiClient } from "../api/client";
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

describe("SettingsPage (Modern Blue-White Config Center)", () => {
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
    vi.spyOn(apiClient, "listConnectionTemplates").mockResolvedValue({ templates: [] });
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

  it("tests unsaved form draft credentials directly without saving and displays honest 0600 key copy", async () => {
    const user = userEvent.setup();
    const testSpy = vi.spyOn(apiClient, "testModelConnection").mockResolvedValue({
      kb: "ai-papers",
      state: "passed",
      model: "deepseek/deepseek-chat",
      message: "DeepSeek 响应正常",
      sources: {},
      capabilities: ["chat"],
    });

    renderSettings();

    expect(await screen.findByText(/本地仅当前用户可读 \(0600\)，接口永不回传明文/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /DeepSeek/ }));
    expect(screen.getByLabelText(/模型标识/)).toHaveValue("deepseek/deepseek-chat");

    const keyInput = screen.getByLabelText(/API Key/);
    await user.type(keyInput, "sk-unsaved-draft-999");

    await user.click(screen.getByRole("button", { name: "测试连接" }));
    expect(testSpy).toHaveBeenCalledTimes(1);
    expect(testSpy).toHaveBeenCalledWith({
      kb: "ai-papers",
      model: "deepseek/deepseek-chat",
      api_key: "sk-unsaved-draft-999",
      api_base: "https://api.deepseek.com/v1",
    });
    expect(await screen.findByText(/连接畅通：DeepSeek 响应正常/)).toBeInTheDocument();
  });

  it("switches across validation comparison cards, parser providers, and 3-state appearance cards", async () => {
    const user = userEvent.setup();
    renderSettings();

    // Validation tab
    await user.click(screen.getByRole("button", { name: /导入与容错/ }));
    expect(screen.getByText("智能容错")).toBeInTheDocument();
    expect(screen.getByText("严格审计")).toBeInTheDocument();

    // Parsers tab
    await user.click(screen.getByRole("button", { name: /文档解析器/ }));
    expect(screen.getByText(/内置轻量解析器/)).toBeInTheDocument();

    // Appearance tab -> switch to dark midnight blue
    await user.click(screen.getByRole("button", { name: /知识库与外观/ }));
    await user.click(screen.getByRole("button", { name: /深邃午夜蓝/ }));
    expect(useAppStore.getState().themeMode).toBe("dark");
    expect(useAppStore.getState().theme).toBe("dark");
  });
});
