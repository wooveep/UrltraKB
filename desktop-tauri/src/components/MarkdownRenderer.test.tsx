import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  highlightCodeWithShiki,
  MarkdownRenderer,
  renderMarkdownToHtml,
  rewriteAssetImageSrc,
} from "./MarkdownRenderer";

describe("MarkdownRenderer & asset rewriting", () => {
  afterEach(() => {
    delete window.__TAURI_INTERNALS__;
  });

  it("rewrites relative image paths to ultrakb-asset:// inside Tauri runtime", () => {
    window.__TAURI_INTERNALS__ = {};
    const url = rewriteAssetImageSrc("images/fig1.png", "demo-kb");
    expect(url).toBe("ultrakb-asset://localhost/api/v1/image?kb=demo-kb&path=images%2Ffig1.png");

    const apiUrl = rewriteAssetImageSrc("/api/v1/image?path=charts/c.png", "demo-kb");
    expect(apiUrl).toBe(
      "ultrakb-asset://localhost/api/v1/image?path=charts%2Fc.png&kb=demo-kb",
    );
  });

  it("renders KaTeX math, Mermaid blocks, code headers, and strips YAML frontmatter", () => {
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
    expect(html).toContain("katex");
    expect(html).toContain("ukb-code-block");
    expect(html).toContain("ukb-code-lang");
    expect(html).toContain("python");
    expect(html).toContain("data-copy-code=");
    expect(html).toContain("data-mermaid=");
    expect(html).toContain("graph LR; A--&gt;B;");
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

  it("highlights known languages with Shiki and gracefully falls back for unknown or plain text", async () => {
    const lightHtml = await highlightCodeWithShiki("const x = 42;", "ts", "light");
    expect(lightHtml).toContain("shiki");
    expect(lightHtml).toContain("github-light");

    const darkHtml = await highlightCodeWithShiki("const x = 42;", "ts", "dark");
    expect(darkHtml).toContain("shiki");
    expect(darkHtml).toContain("github-dark");

    // Plain text and unknown languages return null so escaped <pre><code> fallback stays intact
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
