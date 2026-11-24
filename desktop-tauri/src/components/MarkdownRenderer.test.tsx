import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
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

  it("renders KaTeX math, Mermaid blocks, and strips YAML frontmatter", () => {
    const md = [
      "---",
      "type: Concept",
      "description: Demo",
      "---",
      "# Attention",
      "Inline math $E=mc^2$ and block:",
      "$$\\alpha + \\beta = \\gamma$$",
      "```mermaid",
      "graph LR; A-->B;",
      "```",
    ].join("\n");

    const html = renderMarkdownToHtml(md, { kb: "demo" });
    expect(html).not.toContain("type: Concept");
    expect(html).toContain("katex");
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
});
