import React, { useEffect, useMemo, useRef } from "react";
import MarkdownIt from "markdown-it";
import katex from "katex";
import { buildAssetUrl } from "../api/tauriBridge";
import { useAppStore } from "../store/useAppStore";

export interface MarkdownRendererProps {
  content: string;
  kb?: string;
  apiBaseUrl?: string;
  className?: string;
  enableCitations?: boolean;
  onWikilinkClick?: (target: string) => void;
  onCitationClick?: (citationIndex: number) => void;
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/**
 * Rewrite relative wiki image paths or `/api/v1/image` paths to `ultrakb-asset://`
 * (when inside Tauri) so images never embed bearer tokens in URLs.
 */
export function rewriteAssetImageSrc(
  rawSrc: string,
  kb?: string,
  fallbackBaseUrl?: string,
): string {
  const src = rawSrc.trim();
  if (!src) return src;
  if (
    src.startsWith("ultrakb-asset://") ||
    src.startsWith("data:") ||
    src.startsWith("blob:") ||
    src.startsWith("http://") ||
    src.startsWith("https://")
  ) {
    return src;
  }

  if (src.startsWith("/api/v1/image") || src.startsWith("/api/v1/document/source-image")) {
    const [pathname, query] = src.split("?");
    const params: Record<string, string> = {};
    if (query) {
      const parsed = new URLSearchParams(query);
      parsed.forEach((v, k) => {
        params[k] = v;
      });
    }
    if (kb && !params.kb) params.kb = kb;
    return buildAssetUrl(pathname, params, fallbackBaseUrl);
  }

  const cleanRel = src.replace(/^\.?\//, "");
  return buildAssetUrl("/api/v1/image", { kb: kb || "default", path: cleanRel }, fallbackBaseUrl);
}

/**
 * Strip YAML frontmatter block (`---\n...\n---`) before rendering wiki body.
 */
export function stripFrontmatter(markdown: string): string {
  const match = markdown.match(/^---\r?\n[\s\S]*?\r?\n---\r?\n?/);
  return match ? markdown.slice(match[0].length) : markdown;
}

/**
 * Render markdown with KaTeX math (`$...$` / `$$...$$`), `[[wikilink]]` pills,
 * enhanced code blocks with language badge + copy button, Mermaid placeholders,
 * optional numbered citation chips `[1]`, and rewritten `ultrakb-asset://` images.
 */
export function renderMarkdownToHtml(
  markdown: string,
  options: { kb?: string; apiBaseUrl?: string; enableCitations?: boolean } = {},
): string {
  const mathTokens: string[] = [];
  const stashMath = (expr: string, displayMode: boolean): string => {
    const idx = mathTokens.length;
    try {
      mathTokens.push(
        katex.renderToString(expr.trim(), {
          displayMode,
          throwOnError: false,
          strict: false,
        }),
      );
    } catch {
      mathTokens.push(`<code>${escapeHtml(expr)}</code>`);
    }
    return `UKBMATHTOKEN${idx}ENDTOKEN`;
  };

  // Preserve fenced code blocks so `$` inside code isn't treated as math
  const codeFenceStash: string[] = [];
  let preprocessed = stripFrontmatter(markdown).replace(/```[\s\S]*?```/g, (block) => {
    const idx = codeFenceStash.length;
    codeFenceStash.push(block);
    return `UKBCODEFENCE${idx}ENDFENCE`;
  });

  // Block math $$...$$
  preprocessed = preprocessed.replace(/\$\$([\s\S]+?)\$\$/g, (_m, expr: string) =>
    stashMath(expr, true),
  );
  // Inline math $...$
  preprocessed = preprocessed.replace(
    /(?<!\$)\$(?!\$)([^\n$]+?)(?<!\$)\$(?!\$)/g,
    (_m, expr: string) => stashMath(expr, false),
  );

  // Convert [[target]] or [[target|label]] outside code blocks
  preprocessed = preprocessed.replace(/\[\[([^[\]]+)\]\]/g, (_m, inner: string) => {
    const [rawTarget, rawAlias] = inner.split("|");
    const target = rawTarget.trim();
    const label = (rawAlias ?? rawTarget).trim();
    if (!target || target.startsWith("original:")) {
      return `<span class="inline-block rounded bg-[var(--bg-elevated)] px-1.5 py-0.5 font-mono text-xs text-[var(--text-secondary)]">${escapeHtml(inner)}</span>`;
    }
    return `<a href="#wikilink" class="ukb-wikilink" data-wikilink="${escapeHtml(target)}">${escapeHtml(label)}</a>`;
  });

  // Optional numbered citation pills [1], [2] (skipping markdown links [1](url))
  if (options.enableCitations) {
    preprocessed = preprocessed.replace(
      /(?<!\[)\[(\d{1,3})\](?!\()/g,
      (_m, num: string) =>
        `<button type="button" class="ukb-citation-badge" data-citation="${num}" aria-label="核对出处 ${num}">${num}</button>`,
    );
  }

  // Restore fenced code blocks
  preprocessed = preprocessed.replace(
    /UKBCODEFENCE(\d+)ENDFENCE/g,
    (_m, idx: string) => codeFenceStash[Number(idx)] ?? "",
  );

  const md = new MarkdownIt({
    html: true,
    linkify: true,
    typographer: false,
  });

  const defaultImage =
    md.renderer.rules.image ??
    ((tokens, idx, opts, _env, self) => self.renderToken(tokens, idx, opts));

  md.renderer.rules.image = (tokens, idx, opts, env, self) => {
    const token = tokens[idx];
    const srcIdx = token.attrIndex("src");
    if (srcIdx >= 0 && token.attrs) {
      const original = String(token.attrs[srcIdx][1]);
      token.attrs[srcIdx][1] = rewriteAssetImageSrc(original, options.kb, options.apiBaseUrl);
    }
    return defaultImage(tokens, idx, opts, env, self);
  };

  md.renderer.rules.fence = (tokens, idx) => {
    const token = tokens[idx];
    const rawInfo = token.info.trim();
    const lang = rawInfo.split(/\s+/)[0]?.toLowerCase() || "";
    const codeText = token.content;

    if (lang === "mermaid") {
      return `<div class="ukb-mermaid-container" data-mermaid="${escapeHtml(codeText.trim())}"><pre class="text-xs opacity-75">${escapeHtml(codeText.trim())}</pre></div>`;
    }

    const encodedCode = encodeURIComponent(codeText);
    const displayLang = lang || "text";
    return (
      `<div class="ukb-code-block">` +
      `<div class="ukb-code-header">` +
      `<span class="ukb-code-lang">${escapeHtml(displayLang)}</span>` +
      `<button type="button" class="ukb-code-copy" data-copy-code="${escapeHtml(encodedCode)}" aria-label="复制代码">复制</button>` +
      `</div>` +
      `<pre><code class="language-${escapeHtml(displayLang)}">${escapeHtml(codeText)}</code></pre>` +
      `</div>`
    );
  };

  let html = md.render(preprocessed);
  html = html.replace(
    /UKBMATHTOKEN(\d+)ENDTOKEN/g,
    (_m, idx: string) => mathTokens[Number(idx)] ?? "",
  );
  return html;
}

export const MarkdownRenderer: React.FC<MarkdownRendererProps> = ({
  content,
  kb,
  apiBaseUrl,
  className = "",
  enableCitations = false,
  onWikilinkClick,
  onCitationClick,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const theme = useAppStore((s) => s.theme);

  const html = useMemo(
    () => renderMarkdownToHtml(content, { kb, apiBaseUrl, enableCitations }),
    [content, kb, apiBaseUrl, enableCitations],
  );

  useEffect(() => {
    const root = containerRef.current;
    if (!root) return;
    const nodes = root.querySelectorAll<HTMLElement>("[data-mermaid]");
    if (nodes.length === 0) return;

    let cancelled = false;
    void import("mermaid")
      .then(async ({ default: mermaid }) => {
        if (cancelled) return;
        mermaid.initialize({
          startOnLoad: false,
          securityLevel: "strict",
          theme: theme === "dark" ? "dark" : "neutral",
        });
        let counter = 0;
        for (const el of Array.from(nodes)) {
          if (cancelled) break;
          const definition = el.getAttribute("data-mermaid") ?? "";
          if (!definition) continue;
          try {
            const id = `ukb-mmd-${Date.now()}-${counter++}`;
            const rendered = await mermaid.render(id, definition);
            if (!cancelled) {
              el.innerHTML = rendered.svg;
            }
          } catch {
            // Keep preformatted source fallback when diagram syntax is incomplete.
          }
        }
      })
      .catch(() => {
        // Mermaid failed to load in restricted environment; fallback stays visible.
      });

    return () => {
      cancelled = true;
    };
  }, [html, theme]);

  const handleClick = (event: React.MouseEvent<HTMLDivElement>) => {
    const targetEl = event.target as HTMLElement | null;
    if (!targetEl) return;

    const copyBtn = targetEl.closest<HTMLButtonElement>("[data-copy-code]");
    if (copyBtn) {
      event.preventDefault();
      const encoded = copyBtn.getAttribute("data-copy-code") ?? "";
      const text = decodeURIComponent(encoded);
      if (navigator.clipboard?.writeText) {
        void navigator.clipboard.writeText(text).then(() => {
          copyBtn.textContent = "已复制";
          window.setTimeout(() => {
            copyBtn.textContent = "复制";
          }, 1500);
        });
      }
      return;
    }

    const citationBtn = targetEl.closest<HTMLElement>("[data-citation]");
    if (citationBtn && onCitationClick) {
      event.preventDefault();
      const num = Number(citationBtn.getAttribute("data-citation"));
      if (Number.isFinite(num)) onCitationClick(num);
      return;
    }

    const wikilink = targetEl.closest<HTMLElement>("[data-wikilink]");
    if (wikilink) {
      event.preventDefault();
      const linkTarget = wikilink.getAttribute("data-wikilink");
      if (linkTarget && onWikilinkClick) {
        onWikilinkClick(linkTarget);
      }
    }
  };

  return (
    <div
      ref={containerRef}
      className={`ukb-markdown ${className}`}
      onClick={handleClick}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
};
