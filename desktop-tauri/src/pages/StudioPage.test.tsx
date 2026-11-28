import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { clearMocks, mockIPC } from "@tauri-apps/api/mocks";
import { ApiError, apiClient } from "../api/client";
import { useAppStore } from "../store/useAppStore";
import { SKILL_PRESET_TEMPLATES, StudioPage } from "./StudioPage";

function renderStudio() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <StudioPage />
    </QueryClientProvider>,
  );
}

describe("StudioPage (Deck, Word DOCX Templates & Universal Skill Gallery)", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useAppStore.setState({
      activeKb: "demo-kb",
      connection: {
        baseUrl: "http://127.0.0.1:8765",
        token: "secret-tok",
        port: 8765,
        pid: 1,
        version: "2.0.0",
        devMode: true,
        online: true,
      },
    });

    vi.spyOn(apiClient, "listDecks").mockResolvedValue({
      decks: [{ name: "topic-briefing" }],
    });
    vi.spyOn(apiClient, "getDeckHtml").mockResolvedValue(
      "<!doctype html><html><body><section class='slide'>Overview</section></body></html>",
    );
    vi.spyOn(apiClient, "listSkills").mockResolvedValue({
      skills: [{ name: "domain-qa-advisor" }],
    });
    vi.spyOn(apiClient, "getSkillContent").mockResolvedValue({
      name: "domain-qa-advisor",
      content: "# 领域决策顾问\n\n基于知识库提供专业问答与决策建议。",
    });
    vi.spyOn(apiClient, "listDocxTemplates").mockResolvedValue({
      templates: [
        {
          id: "builtin-report",
          name: "内置标准报告模板",
          filename: "builtin-report.docx",
          builtin: true,
          mode: "style_outline",
          placeholders: [],
          headings: ["一、背景与目标", "二、核心分析"],
        },
      ],
    });
    vi.spyOn(apiClient, "listDocxDocuments").mockResolvedValue({
      documents: [
        {
          name: "study-report",
          title: "专题研究报告",
          template_id: "builtin-report",
          template_name: "内置标准报告模板",
          intent: "整理核心结论",
          path: "output/docx/docs/study-report/study-report.docx",
          size_bytes: 12000,
          created_at: "2026-11-26T12:00:00Z",
        },
      ],
    });
    vi.spyOn(apiClient, "getDocxPreview").mockResolvedValue({
      name: "study-report",
      title: "专题研究报告",
      template_id: "builtin-report",
      template_name: "内置标准报告模板",
      intent: "整理核心结论",
      path: "output/docx/docs/study-report/study-report.docx",
      size_bytes: 12000,
      created_at: "2026-11-26T12:00:00Z",
      preview_html: "<h1>专题研究报告</h1><p>核心分析内容</p>",
      content_version: "previewed-revision",
    });
  });

  it("renders authenticated Deck srcDoc preview, theme selector, and submits selected skill_name", async () => {
    const user = userEvent.setup();
    const name = "季度复盘 2026";
    const createDeckSpy = vi.spyOn(apiClient, "createDeck").mockResolvedValue({
      status: "ok",
      name,
      path: `output/decks/${name}/index.html`,
    });

    renderStudio();

    const iframe = (await screen.findByTitle(
      "Deck 幻灯片沙箱预览：topic-briefing",
    )) as HTMLIFrameElement;
    expect(iframe.getAttribute("srcdoc")).toContain("Overview");
    expect(screen.getByRole("button", { name: /全屏演示/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /导出 HTML/ })).toBeInTheDocument();

    expect(screen.getByRole("radio", { name: /清爽商务/ })).toHaveAttribute("aria-checked", "true");
    await user.click(screen.getByRole("radio", { name: /暖白杂志/ }));
    expect(screen.getByRole("radio", { name: /暖白杂志/ })).toHaveAttribute("aria-checked", "true");

    await user.type(screen.getByLabelText("Deck 名称"), name);
    await user.type(screen.getByLabelText("演示意图与大纲"), "面向决策层的 10 页专题汇报");
    await user.click(screen.getByRole("button", { name: "生成幻灯片" }));

    await waitFor(() => {
      expect(createDeckSpy).toHaveBeenCalledWith({
        kb: "demo-kb",
        name,
        intent: "面向决策层的 10 页专题汇报",
        skill_name: "ultrakb-deck-editorial",
        replace: true,
      });
      expect(apiClient.getDeckHtml).toHaveBeenCalledWith("demo-kb", name);
    });
  });

  it("sends a desktop Deck only to the initial sandboxed loopback frame", async () => {
    vi.stubGlobal("__TAURI_INTERNALS__", {});
    try {
      renderStudio();
      const iframe = await screen.findByTitle<HTMLIFrameElement>("Deck 幻灯片沙箱预览：topic-briefing");
      expect(iframe).toHaveAttribute("src", "http://127.0.0.1:8765/api/v1/deck-preview-frame");
      expect(iframe).toHaveAttribute("sandbox", "allow-scripts");
      expect(iframe).not.toHaveAttribute("srcdoc");
      const send = vi.spyOn(iframe.contentWindow!, "postMessage");
      fireEvent.load(iframe);
      fireEvent.load(iframe);
      expect(send).toHaveBeenCalledExactlyOnceWith({
        type: "ultrakb-deck",
        html: expect.stringContaining("Overview"),
      }, "*");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("provides 5 domain-agnostic Skill presets, previews SKILL.md, and displays clear inline error feedback on RateLimitError", async () => {
    const user = userEvent.setup();
    expect(SKILL_PRESET_TEMPLATES).toHaveLength(5);
    // Ensure presets are completely domain-agnostic (no sample-specific virtualization terms)
    for (const preset of SKILL_PRESET_TEMPLATES) {
      expect(preset.intent).not.toMatch(/VMware|vSphere|WinSphere|虚拟化/i);
    }

    vi.spyOn(apiClient, "createSkill").mockRejectedValue(
      new ApiError(429, "Skill generation failed: RateLimitError"),
    );

    renderStudio();

    await user.click(screen.getByRole("tab", { name: /Skill 技能画廊/ }));

    await user.click(screen.getByRole("button", { name: "条款核查比对" }));
    expect(screen.getByLabelText("Skill 名称")).toHaveValue("compliance-spec-checker");

    const previewCard = await screen.findByTestId("skill-preview-card");
    expect(previewCard).toHaveTextContent("SKILL.md 预览 · domain-qa-advisor");

    await user.click(screen.getByRole("button", { name: "构建 Skill 技能包" }));
    const banner = await screen.findByTestId("skill-feedback-banner");
    expect(banner).toHaveTextContent("限流");
  });

  it("supports Word DOCX Studio tab with template selection, generation, and live HTML preview", async () => {
    const user = userEvent.setup();
    const genSpy = vi.spyOn(apiClient, "generateDocxDocument").mockResolvedValue({
      status: "done",
      document: {
        name: "weekly-brief",
        title: "周度研究简报",
        template_id: "builtin-report",
        template_name: "内置标准报告模板",
        intent: "生成周报",
        path: "output/docx/docs/weekly-brief/weekly-brief.docx",
        size_bytes: 9800,
        created_at: "2026-11-26T13:00:00Z",
        preview_html: "<h1>周度研究简报</h1>",
        content_version: "generated-revision",
      },
    });

    renderStudio();

    await user.click(screen.getByRole("tab", { name: /文档 Word/ }));

    const previewIframe = (await screen.findByTitle(
      "Word 文档预览：study-report",
    )) as HTMLIFrameElement;
    expect(previewIframe.getAttribute("srcdoc")).toContain("专题研究报告");
    expect(screen.getByRole("button", { name: /上传模板/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /导出 \.docx/ })).toBeInTheDocument();

    await user.type(screen.getByLabelText("文档名称"), "weekly-brief");
    await user.type(screen.getByLabelText("写作意图与内容要求"), "整理本周核心进展与结论");
    await user.click(screen.getByRole("button", { name: "生成 Word 文档" }));

    await waitFor(() => {
      expect(genSpy).toHaveBeenCalledWith({
        kb: "demo-kb",
        name: "weekly-brief",
        intent: "整理本周核心进展与结论",
        template_id: "builtin-report",
        replace: true,
      });
    });
    expect(await screen.findByTestId("docx-feedback-banner")).toHaveTextContent("weekly-brief.docx");
  });

  it("passes the displayed preview revision to the DOCX export", async () => {
    const user = userEvent.setup();
    const download = vi.spyOn(apiClient, "downloadDocxDocument")
      .mockRejectedValue(new ApiError(409, "文档已更新，请重新打开预览后导出。"));
    renderStudio();
    await user.click(screen.getByRole("tab", { name: /文档 Word/ }));
    await screen.findByTitle("Word 文档预览：study-report");
    await user.click(screen.getByRole("button", { name: /导出 \.docx/ }));
    expect(download).toHaveBeenCalledWith("demo-kb", "study-report", "previewed-revision");
  });

  it("opens native save for PPTX and for the displayed DOCX revision", async () => {
    const user = userEvent.setup();
    const invoke = vi.fn(() => null);
    mockIPC(invoke);
    try {
      renderStudio();
      await user.click(await screen.findByRole("button", { name: "导出 PPTX" }));
      await waitFor(() => expect(invoke).toHaveBeenCalledWith("save_office_export", {
        request: { format: "pptx", kb: "demo-kb", name: "topic-briefing" },
      }));
      await user.click(screen.getByRole("tab", { name: /文档 Word/ }));
      await screen.findByTitle("Word 文档预览：study-report");
      await user.click(screen.getByRole("button", { name: /导出 \.docx/ }));
      await waitFor(() => expect(invoke).toHaveBeenCalledWith("save_office_export", {
        request: {
          format: "docx", kb: "demo-kb", name: "study-report", contentVersion: "previewed-revision",
        },
      }));
    } finally {
      clearMocks();
    }
  });
});
