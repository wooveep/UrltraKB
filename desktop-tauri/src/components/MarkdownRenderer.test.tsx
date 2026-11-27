import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { mockConvertFileSrc } from "@tauri-apps/api/mocks";
import {
  highlightCodeWithShiki,
  MarkdownRenderer,
  renderMarkdownToHtml,
  resolveShikiLang,
  rewriteAssetImageSrc,
} from "./MarkdownRenderer";

describe("MarkdownRenderer & asset rewriting", () => {
  afterEach(() => {
    delete window.__TAURI_INTERNALS__;
  });

  it.each([
    ["linux", "ultrakb-asset://localhost"],
    ["macos", "ultrakb-asset://localhost"],
    ["windows", "http://ultrakb-asset.localhost"],
  ])("routes Wiki images through Tauri's %s asset origin", (platform, origin) => {
    mockConvertFileSrc(platform);
    const url = rewriteAssetImageSrc("images/fig1.png", "demo-kb");
    expect(url).toBe(`${origin}/api/v1/image?kb=demo-kb&path=images%2Ffig1.png`);

    const apiUrl = rewriteAssetImageSrc("/api/v1/image?path=charts/c.png", "demo-kb");
    expect(apiUrl).toBe(
      `${origin}/api/v1/image?path=charts%2Fc.png&kb=demo-kb`,
    );
  });

  it("emits lazy KaTeX math markers, Mermaid blocks, code headers, strips frontmatter, and hydrates KaTeX on demand", async () => {
    const md = [
      "---",
      "type: Concept",
      "description: Demo",
      "---",
      "# Attention",
      "Inline math $E=mc^2$ and block:",
      "$$\\alpha + \\beta = \\gamma$$",
      "```python",
      "print('hello')",
      "```",
      "```mermaid",
      "graph LR; A-->B;",
      "```",
    ].join("\n");

    const html = renderMarkdownToHtml(md, { kb: "demo" });
    expect(html).not.toContain("type: Concept");
    expect(html).toContain("data-katex-expr=");
    expect(html).toContain("ukb-code-block");
    expect(html).toContain("ukb-code-lang");
    expect(html).toContain("python");
    expect(html).toContain("data-copy-code=");
    expect(html).toContain("data-mermaid=");
    expect(html).toContain("graph LR; A--&gt;B;");

    const { container } = render(<MarkdownRenderer kb="demo" content={md} />);
    await waitFor(() => {
      expect(container.querySelector(".katex")).not.toBeNull();
    });
  });

  it("fires onWikilinkClick when clicking [[wikilink]] chips", async () => {
    const user = userEvent.setup();
    const onWikilinkClick = vi.fn();

    render(
      <MarkdownRenderer
        kb="demo"
        content="See [[concepts/attention|注意力机制]] for details."
        onWikilinkClick={onWikilinkClick}
      />,
    );

    const chip = screen.getByText("注意力机制");
    await user.click(chip);
    expect(onWikilinkClick).toHaveBeenCalledWith("concepts/attention");
  });

  it("renders clickable citation badges [1] when enableCitations is enabled", async () => {
    const user = userEvent.setup();
    const onCitationClick = vi.fn();

    render(
      <MarkdownRenderer
        kb="demo"
        content="KV-Cache 显著降低自回归解码延迟 [1]，并与分页注意力协同 [2]。"
        enableCitations
        onCitationClick={onCitationClick}
      />,
    );

    await user.click(screen.getByRole("button", { name: "核对出处 1" }));
    expect(onCitationClick).toHaveBeenCalledWith(1);

    await user.click(screen.getByRole("button", { name: "核对出处 2" }));
    expect(onCitationClick).toHaveBeenCalledWith(2);
  });

  it("renders imported HTML as text and keeps formatted Markdown", () => {
    const { container } = render(
      <MarkdownRenderer content={'<span data-document-html="true">Imported</span>\n\n**Wiki**'} />,
    );

    expect(container.querySelector("[data-document-html]")).toBeNull();
    expect(container).toHaveTextContent('<span data-document-html="true">Imported</span>');
    expect(container.querySelector("strong")).toHaveTextContent("Wiki");
  });

  it("limits wiki links, citations and math to Markdown content", () => {
    const content = [
      "| Page |",
      "| ---- |",
      '| [[concepts/cache\\|Cache & <label>]] |',
      "",
      '[1](https://example.com "[[wiki]] [2] $x$") and [3]',
      "",
      "`[[code]] [4] $literal$`",
      "",
      "~~~text",
      "[[fenced]] [5] $literal$",
      "~~~",
    ].join("\n");

    const { container } = render(<MarkdownRenderer content={content} enableCitations />);
    const wiki = screen.getByRole("link", { name: "Cache & <label>" });
    expect(wiki).toHaveAttribute("data-wikilink", "concepts/cache");
    expect(wiki.closest("td")).not.toBeNull();
    expect(screen.getByRole("link", { name: "1" })).toHaveAttribute("title", "[[wiki]] [2] $x$");
    expect(screen.getAllByRole("button", { name: /核对出处/ })).toEqual([
      screen.getByRole("button", { name: "核对出处 3" }),
    ]);
    expect(container.querySelectorAll("[data-wikilink]")).toHaveLength(1);
    expect(container.querySelector("[data-katex-expr]")).toBeNull();
    expect(container).toHaveTextContent("[[code]] [4] $literal$");
    expect(container).toHaveTextContent("[[fenced]] [5] $literal$");
  });

  it("highlights curated shiki/core languages with aliases and gracefully falls back for unknown or plain text", async () => {
    expect(resolveShikiLang("ts")).toBe("typescript");
    expect(resolveShikiLang("py")).toBe("python");
    expect(resolveShikiLang("rs")).toBe("rust");
    expect(resolveShikiLang("sh")).toBe("bash");
    expect(resolveShikiLang("unknown-fake-lang-xyz")).toBeNull();

    const lightHtml = await highlightCodeWithShiki("const x = 42;", "ts", "light");
    expect(lightHtml).toContain("shiki");
    expect(lightHtml).toContain("github-light");

    const darkHtml = await highlightCodeWithShiki("fn main() {}", "rust", "dark");
    expect(darkHtml).toContain("shiki");
    expect(darkHtml).toContain("github-dark");

    // Plain text and unsupported languages return null so escaped <pre><code> fallback stays intact
    expect(await highlightCodeWithShiki("plain notes", "text", "light")).toBeNull();
    expect(await highlightCodeWithShiki("some code", "unknown-fake-lang-xyz", "dark")).toBeNull();

    render(
      <MarkdownRenderer
        kb="demo"
        content={"```unknown-fake-lang-xyz\nhello_fallback()\n```"}
      />,
    );
    expect(screen.getByText("hello_fallback()")).toBeInTheDocument();
  });
});
