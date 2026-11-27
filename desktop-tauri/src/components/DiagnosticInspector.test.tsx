import { describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { DiagnosticInspector } from "./DiagnosticInspector";
import type { DeferredPageItem, DiagnosticItem } from "../api/types";
import { apiClient } from "../api/client";

const sampleDiagnostics: DiagnosticItem[] = [
  {
    code: "ghost_wikilinks_stripped",
    severity: "auto_repaired",
    stage: "compiling_pages",
    message: "自动剥离 3 个未定义双链，已保留原文字",
    target_path: "wiki/concepts/foo.md",
    repair_action: "stripped_brackets",
    recoverable: false,
    suggested_action: "none",
  },
  {
    code: "parser_fallback_markitdown",
    severity: "soft_warning",
    stage: "parsing",
    message: "MinerU 端点不可达，已自动降级为内置轻量解析层",
    target_path: "raw/paper.pdf",
    repair_action: "fallback_builtin_light",
    recoverable: true,
    suggested_action: "configure_parser",
  },
  {
    code: "encrypted_pdf_rejected",
    severity: "hard_error",
    stage: "acquiring",
    message: "检测到加密 PDF，无法读取文本层",
    target_path: "raw/secret.pdf",
    repair_action: null,
    recoverable: true,
    suggested_action: "retry_item",
  },
];

const sampleDeferred: DeferredPageItem[] = [
  {
    page_path: "wiki/concepts/kv-cache.md",
    reason: "单页 JSON 输出截断，已跳过并保留其余成功页面",
    stage: "compiling_pages",
    recoverable: true,
  },
];

describe("DiagnosticInspector", () => {
  it("shows the frozen unknown-send approval before sending a replacement OCR request", async () => {
    const user = userEvent.setup();
    const preview = {
      operation_id: "fixed-operation",
      vlm_resubmission: { pages: [2], max_ocr_calls: 8, max_model_calls: 5 },
    };
    const prepare = vi.spyOn(apiClient, "previewVlmResubmission").mockResolvedValue(preview);
    const confirm = vi.spyOn(apiClient, "confirmVlmResubmission").mockResolvedValue();
    const diagnostics = vi.spyOn(apiClient, "getSourceDiagnostics").mockResolvedValue({
      kb: "manuals", source_id: "source", diagnostics: [], deferred_pages: [],
    });
    const queries = new QueryClient();
    const invalidateQueries = vi.spyOn(queries, "invalidateQueries");
    try {
      render(
        <QueryClientProvider client={queries}>
          <DiagnosticInspector kb="manuals" sourceId="source" diagnostics={[]} vlmUnknownPages={[2]} />
        </QueryClientProvider>,
      );
      await user.click(screen.getByRole("button", { name: "查看 OCR 重发范围" }));
      expect(prepare).toHaveBeenCalledWith("manuals", "source");
      expect(screen.getByText(/可能重复计费/)).toBeInTheDocument();
      expect(screen.getByText(/总模型调用上限 5/)).toBeInTheDocument();
      expect(confirm).not.toHaveBeenCalled();
      await user.click(screen.getByRole("button", { name: "确认重发 OCR" }));
      expect(confirm).toHaveBeenCalledOnce();
      expect(confirm).toHaveBeenCalledWith("manuals", preview);
      expect(diagnostics).toHaveBeenCalledWith("source", "manuals");
      expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ["kb-docs", "manuals"] });
    } finally {
      prepare.mockRestore();
      confirm.mockRestore();
      diagnostics.mockRestore();
    }
  });

  it("filters across auto_repaired, soft_warning, deferred_pages and hard_error categories", async () => {
    const user = userEvent.setup();
    render(
      <DiagnosticInspector
        sourceId="src-101"
        sourceName="paper.pdf"
        diagnostics={sampleDiagnostics}
        deferredPages={sampleDeferred}
      />,
    );

    expect(screen.getByText(/自动剥离 3 个未定义双链/)).toBeInTheDocument();
    expect(screen.getByText(/stripped_brackets/)).toBeInTheDocument();
    expect(screen.getByText(/wiki\/concepts\/kv-cache\.md/)).toBeInTheDocument();

    // Filter to auto_repaired only
    await user.click(screen.getByRole("tab", { name: /已自动修复/ }));
    expect(screen.getByText(/自动剥离 3 个未定义双链/)).toBeInTheDocument();
    expect(screen.queryByText(/检测到加密 PDF/)).not.toBeInTheDocument();

    // Filter to deferred_pages only
    await user.click(screen.getByRole("tab", { name: /待补衍生页/ }));
    expect(screen.getByText(/wiki\/concepts\/kv-cache\.md/)).toBeInTheDocument();
    expect(screen.queryByText(/自动剥离 3 个未定义双链/)).not.toBeInTheDocument();

    // Filter to hard_error only
    await user.click(screen.getByRole("tab", { name: /硬错误/ }));
    expect(screen.getByText(/检测到加密 PDF/)).toBeInTheDocument();
    expect(screen.queryByText(/MinerU 端点不可达/)).not.toBeInTheDocument();
  });

  it("triggers one-click retry page, retry document, and settings navigation callbacks", async () => {
    const user = userEvent.setup();
    const onRetryPage = vi.fn();
    const onRetrySource = vi.fn();
    const onNavigateSettings = vi.fn();

    render(
      <DiagnosticInspector
        sourceId="src-101"
        diagnostics={sampleDiagnostics}
        deferredPages={sampleDeferred}
        onRetryPage={onRetryPage}
        onRetrySource={onRetrySource}
        onNavigateSettings={onNavigateSettings}
      />,
    );

    await user.click(screen.getByRole("button", { name: "重试单页" }));
    expect(onRetryPage).toHaveBeenCalledWith("src-101", "wiki/concepts/kv-cache.md", undefined, true);

    const retryDocButtons = screen.getAllByRole("button", { name: "重试文档" });
    await user.click(retryDocButtons[0]);
    expect(onRetrySource).toHaveBeenCalledWith("src-101");

    await user.click(screen.getByRole("button", { name: "前往设置" }));
    expect(onNavigateSettings).toHaveBeenCalledTimes(1);
  });

  it("supports collapsible inspection mode", async () => {
    const user = userEvent.setup();
    render(
      <DiagnosticInspector
        sourceId="src-101"
        diagnostics={sampleDiagnostics}
        collapsible
        defaultCollapsed
      />,
    );

    expect(screen.queryByRole("tablist")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /容错诊断检视器/ }));
    expect(screen.getByRole("tablist")).toBeInTheDocument();
  });
});
