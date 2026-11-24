import React, { useEffect, useMemo, useRef } from "react";
import MarkdownIt from "markdown-it";
import katex from "katex";
import { buildAssetUrl } from "../api/tauriBridge";

export interface MarkdownRendererProps {
  content: string;
  kb?: string;
  apiBaseUrl?: string;
  className?: string;
  onWikilinkClick?: (target: string) => void;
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
 * Render markdown with KaTeX math (`$...$` / `$$...$$`), `[[wikilink]]` chips,
 * Mermaid placeholders, and rewritten `ultrakb-asset://` images.
 */
export function renderMarkdownToHtml(
  markdown: string,
  options: { kb?: string; apiBaseUrl?: string } = {},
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
  preprocessed = preprocessed.replace(/(?<!\$)\$(?!\$)([^\n$]+?)(?<!\$)\$(?!\$)/g, (_m, expr: string) =>
    stashMath(expr, false),
  );

  // Restore fenced code blocks
  preprocessed = preprocessed.replace(
    /UKBCODEFENCE(\d+)ENDFENCE/g,
    (_m, idx: string) => codeFenceStash[Number(idx)] ?? "",
  );

  // Convert [[target]] or [[target|label]] outside inline code
  preprocessed = preprocessed.replace(/\[\[([^[\]]+)\]\]/g, (_m, inner: string) => {
    const [rawTarget, rawAlias] = inner.split("|");
    const target = rawTarget.trim();
    const label = (rawAlias ?? rawTarget).trim();
    if (!target || target.startsWith("original:")) {
      return `<span class="inline-block rounded bg-slate-200/70 px-1.5 py-0.5 font-mono text-xs text-slate-700 dark:bg-slate-800 dark:text-slate-300">${escapeHtml(inner)}</span>`;
    }
    return `<a href="#wikilink" class="ukb-wikilink" data-wikilink="${escapeHtml(target)}">${escapeHtml(label)}</a>`;
  });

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

  const defaultFence = md.renderer.rules.fence;
  md.renderer.rules.fence = (tokens, idx, opts, env, self) => {
    const token = tokens[idx];
    const info = token.info.trim().toLowerCase();
    if (info === "mermaid") {
      return `<div class="ukb-mermaid-container" data-mermaid="${escapeHtml(token.content.trim())}"><pre class="text-xs opacity-75">${escapeHtml(token.content.trim())}</pre></div>`;
    }
    return defaultFence
      ? defaultFence(tokens, idx, opts, env, self)
      : self.renderToken(tokens, idx, opts);
  };

  let html = md.render(preprocessed);
  html = html.replace(
    /UKBMATHTOKEN(\d+)ENDTOKEN/g,
    (_m, idx: string) => mathTokens[Number(idx)] ?? "",
  );
  return html;
}

let mermaidInitialized = false;

export const MarkdownRenderer: React.FC<MarkdownRendererProps> = ({
  content,
  kb,
  apiBaseUrl,
  className = "",
  onWikilinkClick,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);

  const html = useMemo(
    () => renderMarkdownToHtml(content, { kb, apiBaseUrl }),
    [content, kb, apiBaseUrl],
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
        if (!mermaidInitialized) {
          mermaid.initialize({
            startOnLoad: false,
            securityLevel: "strict",
            theme: document.documentElement.classList.contains("dark") ? "dark" : "default",
          });
          mermaidInitialized = true;
        }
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
  }, [html]);

  const handleClick = (event: React.MouseEvent<HTMLDivElement>) => {
    const target = (event.target as HTMLElement | null)?.closest<HTMLElement>("[data-wikilink]");
    if (!target) return;
    event.preventDefault();
    const linkTarget = target.getAttribute("data-wikilink");
    if (linkTarget && onWikilinkClick) {
      onWikilinkClick(linkTarget);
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
