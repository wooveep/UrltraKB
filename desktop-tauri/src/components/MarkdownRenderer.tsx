import React, { useEffect, useMemo, useRef } from "react";
import MarkdownIt from "markdown-it";
import type { HighlighterCore, LanguageRegistration } from "shiki/core";
import { buildAssetUrl } from "../api/tauriBridge";
import { useAppStore, type ResolvedTheme } from "../store/useAppStore";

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

const PLAIN_TEXT_LANGS = new Set(["", "text", "txt", "plain", "plaintext"]);

type LangModule = { default: LanguageRegistration[] | LanguageRegistration };

/**
 * Curated 20 languages loaded strictly on demand via `shiki/core` to avoid bundling
 * all 400+ Shiki grammars (~12MB+ savings).
 */
const SHIKI_LANG_LOADERS = {
  python: () => import("shiki/langs/python.mjs") as Promise<LangModule>,
  typescript: () => import("shiki/langs/typescript.mjs") as Promise<LangModule>,
  javascript: () => import("shiki/langs/javascript.mjs") as Promise<LangModule>,
  tsx: () => import("shiki/langs/tsx.mjs") as Promise<LangModule>,
  jsx: () => import("shiki/langs/jsx.mjs") as Promise<LangModule>,
  rust: () => import("shiki/langs/rust.mjs") as Promise<LangModule>,
  go: () => import("shiki/langs/go.mjs") as Promise<LangModule>,
  java: () => import("shiki/langs/java.mjs") as Promise<LangModule>,
  c: () => import("shiki/langs/c.mjs") as Promise<LangModule>,
  cpp: () => import("shiki/langs/cpp.mjs") as Promise<LangModule>,
  bash: () => import("shiki/langs/bash.mjs") as Promise<LangModule>,
  json: () => import("shiki/langs/json.mjs") as Promise<LangModule>,
  yaml: () => import("shiki/langs/yaml.mjs") as Promise<LangModule>,
  toml: () => import("shiki/langs/toml.mjs") as Promise<LangModule>,
  sql: () => import("shiki/langs/sql.mjs") as Promise<LangModule>,
  html: () => import("shiki/langs/html.mjs") as Promise<LangModule>,
  css: () => import("shiki/langs/css.mjs") as Promise<LangModule>,
  markdown: () => import("shiki/langs/markdown.mjs") as Promise<LangModule>,
  diff: () => import("shiki/langs/diff.mjs") as Promise<LangModule>,
  xml: () => import("shiki/langs/xml.mjs") as Promise<LangModule>,
} as const;

export type SupportedShikiLang = keyof typeof SHIKI_LANG_LOADERS;

const SHIKI_LANG_ALIASES: Record<string, SupportedShikiLang> = {
  py: "python",
  python3: "python",
  ts: "typescript",
  mts: "typescript",
  cts: "typescript",
  js: "javascript",
  mjs: "javascript",
  cjs: "javascript",
  rs: "rust",
  golang: "go",
  "c++": "cpp",
  cc: "cpp",
  cxx: "cpp",
  hpp: "cpp",
  sh: "bash",
  shell: "bash",
  zsh: "bash",
  jsonc: "json",
  yml: "yaml",
  md: "markdown",
  htm: "html",
  svg: "xml",
};

export function resolveShikiLang(lang: string): SupportedShikiLang | null {
  const normalized = lang.trim().toLowerCase();
  if (!normalized || PLAIN_TEXT_LANGS.has(normalized)) return null;
  if (normalized in SHIKI_LANG_LOADERS) return normalized as SupportedShikiLang;
  return SHIKI_LANG_ALIASES[normalized] ?? null;
}

let shikiHighlighterPromise: Promise<HighlighterCore> | null = null;
const loadedLangPromises = new Map<SupportedShikiLang, Promise<void>>();

async function getShikiHighlighter(): Promise<HighlighterCore> {
  if (!shikiHighlighterPromise) {
    shikiHighlighterPromise = Promise.all([
      import("shiki/core"),
      import("shiki/engine/javascript"),
      import("shiki/themes/github-light.mjs"),
      import("shiki/themes/github-dark.mjs"),
    ]).then(([{ createHighlighterCore }, { createJavaScriptRegexEngine }, lightTheme, darkTheme]) =>
      createHighlighterCore({
        themes: [lightTheme.default, darkTheme.default],
        langs: [],
        engine: createJavaScriptRegexEngine(),
      }),
    );
  }
  return shikiHighlighterPromise;
}

/**
 * Highlight code asynchronously using `shiki/core` + pure-JS regex engine (CSP-safe, no WASM)
 * with 20 curated languages and light/dark dual-theme support.
 * Returns `null` for plain text, unsupported languages, or restricted environments so
 * callers cleanly retain the escaped `<pre><code>` fallback.
 */
export async function highlightCodeWithShiki(
  code: string,
  lang: string,
  theme: ResolvedTheme,
): Promise<string | null> {
  const resolvedLang = resolveShikiLang(lang);
  if (!resolvedLang) {
    return null;
  }

  try {
    const highlighter = await getShikiHighlighter();
    if (!highlighter.getLoadedLanguages().includes(resolvedLang)) {
      let pending = loadedLangPromises.get(resolvedLang);
      if (!pending) {
        pending = SHIKI_LANG_LOADERS[resolvedLang]()
          .then((mod) => highlighter.loadLanguage(mod.default))
          .catch((err) => {
            loadedLangPromises.delete(resolvedLang);
            throw err;
          });
        loadedLangPromises.set(resolvedLang, pending);
      }
      await pending;
    }

    const shikiTheme = theme === "dark" ? "github-dark" : "github-light";
    return highlighter.codeToHtml(code, {
      lang: resolvedLang,
      theme: shikiTheme,
    });
  } catch {
    return null;
  }
}

type KatexModule = typeof import("katex");
let katexLoaderPromise: Promise<KatexModule["default"]> | null = null;

async function loadKatex(): Promise<KatexModule["default"]> {
  if (!katexLoaderPromise) {
    katexLoaderPromise = Promise.all([
      import("katex"),
      import("katex/dist/katex.min.css"),
    ]).then(([mod]) => mod.default);
  }
  return katexLoaderPromise;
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

function registerInlineSyntax(md: InstanceType<typeof MarkdownIt>, enableCitations: boolean): void {
  const wikiLink = /\[\[([^[\]\n]+)\]\]/y;
  const citation = /\[(\d{1,3})\](?!\()/y;
  const math = /\$\$([\s\S]+?)\$\$|\$(?!\$)([^\n$]+?)\$(?!\$)/y;

  // Let Markdown parse ordinary links and code first. Render our markup from
  // inline tokens so source text is never interpolated into rendered attributes.
  md.inline.ruler.after("link", "ultrakb_inline", (state, silent) => {
    if (state.linkLevel > 0) return false;
    const start = state.src[state.pos];
    if (start !== "[" && start !== "$") return false;

    wikiLink.lastIndex = citation.lastIndex = math.lastIndex = state.pos;
    const wiki = start === "[" ? wikiLink.exec(state.src) : null;
    const badge = start === "[" && enableCitations && state.src[state.pos - 1] !== "["
      ? citation.exec(state.src)
      : null;
    const equation = start === "$" && state.src[state.pos - 1] !== "$" ? math.exec(state.src) : null;
    const match = wiki ?? badge ?? equation;
    if (!match || state.pos + match[0].length > state.posMax) return false;

    if (!silent) {
      if (wiki) {
        const [rawTarget, rawAlias] = wiki[1].split("|");
        const target = rawTarget.trim();
        const token = state.push("ultrakb_wikilink", "", 0);
        token.attrSet("data-wikilink", target);
        token.content = target && !target.startsWith("original:")
          ? (rawAlias ?? rawTarget).trim()
          : wiki[1];
      } else if (badge) {
        state.push("ultrakb_citation", "", 0).content = badge[1];
      } else if (equation) {
        const token = state.push("ultrakb_math", "span", 0);
        token.content = (equation[1] ?? equation[2]).trim();
        token.markup = equation[1] === undefined ? "$" : "$$";
      }
    }
    state.pos += match[0].length;
    return true;
  });

  md.renderer.rules.ultrakb_wikilink = (tokens, idx) => {
    const token = tokens[idx];
    const target = String(token.attrGet("data-wikilink") ?? "");
    const label = escapeHtml(token.content);
    if (!target || target.startsWith("original:")) {
      return `<span class="inline-block rounded bg-[var(--bg-elevated)] px-1.5 py-0.5 font-mono text-xs text-[var(--text-secondary)]">${label}</span>`;
    }
    return `<a href="#wikilink" class="ukb-wikilink" data-wikilink="${escapeHtml(target)}">${label}</a>`;
  };

  md.renderer.rules.ultrakb_citation = (tokens, idx) => {
    const num = tokens[idx].content;
    return `<button type="button" class="ukb-citation-badge" data-citation="${num}" aria-label="核对出处 ${num}">${num}</button>`;
  };

  md.renderer.rules.ultrakb_math = (tokens, idx) => {
    const { content, markup } = tokens[idx];
    const display = markup === "$$";
    const cls = display ? "ukb-math-block" : "ukb-math-inline";
    const expr = escapeHtml(encodeURIComponent(content));
    return `<span class="${cls}" data-katex-expr="${expr}" data-katex-display="${display}"><code>${escapeHtml(content)}</code></span>`;
  };
}

/**
 * Render markdown with lazy-hydrated KaTeX math markers (`$...$` / `$$...$$`),
 * `[[wikilink]]` pills, enhanced code blocks with language badge + copy button + Shiki
 * hydration markers, Mermaid placeholders, optional numbered citation chips `[1]`,
 * and rewritten `ultrakb-asset://` images.
 */
export function renderMarkdownToHtml(
  markdown: string,
  options: { kb?: string; apiBaseUrl?: string; enableCitations?: boolean } = {},
): string {
  const md = new MarkdownIt({
    html: false,
    linkify: true,
    typographer: false,
  });
  registerInlineSyntax(md, options.enableCitations ?? false);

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
      `<div class="ukb-code-body" data-shiki-lang="${escapeHtml(displayLang)}" data-shiki-code="${escapeHtml(encodedCode)}">` +
      `<pre><code class="language-${escapeHtml(displayLang)}">${escapeHtml(codeText)}</code></pre>` +
      `</div>` +
      `</div>`
    );
  };

  return md.render(stripFrontmatter(markdown));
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

  // Lazily hydrate KaTeX math only when `$`/`$$` markers exist in the rendered markdown
  useEffect(() => {
    const root = containerRef.current;
    if (!root) return;
    const mathNodes = root.querySelectorAll<HTMLElement>("[data-katex-expr]");
    if (mathNodes.length === 0) return;

    let cancelled = false;
    void loadKatex()
      .then((katex) => {
        if (cancelled) return;
        for (const el of Array.from(mathNodes)) {
          if (cancelled) break;
          const encoded = el.getAttribute("data-katex-expr") ?? "";
          const displayMode = el.getAttribute("data-katex-display") === "true";
          try {
            const expr = decodeURIComponent(encoded);
            el.innerHTML = katex.renderToString(expr, {
              displayMode,
              throwOnError: false,
              strict: false,
              trust: false,
            });
            el.setAttribute("data-katex-rendered", "true");
          } catch {
            // Keep inline code fallback on malformed expression
          }
        }
      })
      .catch(() => {
        // Keep code fallback if KaTeX fails to load
      });

    return () => {
      cancelled = true;
    };
  }, [html]);

  // Hydrate Shiki syntax highlighting with light/dark theme support and graceful fallback
  useEffect(() => {
    const root = containerRef.current;
    if (!root) return;
    const codeNodes = root.querySelectorAll<HTMLElement>("[data-shiki-lang]");
    if (codeNodes.length === 0) return;

    let cancelled = false;
    void Promise.all(
      Array.from(codeNodes).map(async (el) => {
        const lang = el.getAttribute("data-shiki-lang") ?? "";
        const encoded = el.getAttribute("data-shiki-code") ?? "";
        let rawCode = "";
        try {
          rawCode = decodeURIComponent(encoded);
        } catch {
          return;
        }
        const highlighted = await highlightCodeWithShiki(rawCode, lang, theme);
        if (!cancelled && highlighted) {
          el.innerHTML = highlighted;
          el.setAttribute("data-shiki-highlighted", theme);
        }
      }),
    );

    return () => {
      cancelled = true;
    };
  }, [html, theme]);

  // Hydrate Mermaid diagrams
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
