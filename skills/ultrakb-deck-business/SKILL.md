---
name: ultrakb-deck-business
description: |
  Use when the user asks the ultrakb chat or Studio to make a deck / slide
  presentation / PPT / slides / 演示稿 / 幻灯片 from their compiled KB content
  in a crisp, light, enterprise business style (清爽商务 / 蓝白 / 汇报 / 方案 /
  架构评审 / 产品白皮书). Generates a polished single-file HTML deck in the
  Clean Business Blue-White visual direction (light slate canvas, crisp white
  cards, enterprise cobalt-blue accent, native CJK typography, print-to-PDF
  ready) — opened in a browser, full-screened, printed, and shared. Does NOT
  apply to generating skills (`ultrakb skill new`) or long-form research reports.
od:
  mode: deck
  output_path_template: "output/decks/{slug}/index.html"
  deck_grammar:
    kind_attr: data-type
    required: [cover, closing]
    allowed: [cover, chapter, thesis, quote, compare, data, closing]
    min_distinct: 4
    max_consecutive_same: 2
---

# Clean Business Blue-White deck skill (清爽商务蓝白)

You are designing an executive-ready presentation, not writing a research report.
Each slide carries ONE clear conclusion. Clean whitespace, sharp typography, and
structured cards carry the narrative — tailored for Chinese and bilingual
technical / product / architecture briefings.

## How this skill is invoked

The user asked to build a deck from the compiled KB via Studio or `ultrakb chat`.
You have wiki-read tools in your normal tool set, plus `write_file` under
`output/**`. Write to the exact output path UltraKB supplies, preserving the
Deck name. If no path is supplied, use a kebab-case slug in
`output/decks/<slug>/index.html`.

## Required output

Exactly one file: `output/decks/<slug>/index.html`.

It must be **100% self-contained**: NO external `<link rel="stylesheet">`, NO
external `<script src>`, NO remote `<img>`, and NO web fonts (`fonts.googleapis.com`
is forbidden and fails validation). All CSS goes in one inline `<style>` in
`<head>`. Keyboard and click navigation JS goes in one inline `<script>` at the
end of `<body>`.

The body is a sequence of `<section class="slide" data-type="...">` blocks.
Each `data-type` MUST be one of the 7 values in §Slide grammar.

Navigation requirements (include both keyboard AND subtle clickable controls so
sandboxed iframe previews work effortlessly):
- `ArrowRight` / `PageDown` / `Space`: next slide
- `ArrowLeft` / `PageUp`: previous slide
- `F`: toggle fullscreen
- `P`: trigger `window.print()`
- Subtle bottom-right click buttons (`←` / `→`) + page indicator (`1 / 12`), hidden
  in `@media print`.

## Design system: Clean Business Blue-White

Use this fixed design system. Do not improvise random hues, do not use rainbow
gradients, do not bring in emojis.

### Color palette

```css
:root {
  --bg:          #f8fafc;  /* crisp slate canvas */
  --surface:     #ffffff;  /* elevated card surface */
  --ink:         #0f172a;  /* primary headline & body text */
  --soft:        #334155;  /* secondary explanation copy */
  --muted:       #64748b;  /* labels, folio, metadata */
  --line:        #e2e8f0;  /* hairline card & divider borders */
  --accent:      #2563eb;  /* PRIMARY enterprise cobalt blue */
  --accent-deep: #1d4ed8;  /* stronger emphasis / active states */
  --accent-soft: #eff6ff;  /* soft blue tint for tags & callouts */
  --teal:        #0d9488;  /* secondary accent for positive metrics only */
}
```

### Type system (local CJK-first stacks — NO web fonts)

```css
--font-sans: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei",
             "Noto Sans SC", "Source Han Sans SC", system-ui, -apple-system,
             "Segoe UI", Roboto, sans-serif;
--font-mono: ui-monospace, "SF Mono", "JetBrains Mono", Menlo, Consolas, monospace;
```

Type scale (use `clamp()` so both 1366px laptops and 2560px displays stay crisp):
* `--type-display`: `clamp(2.4rem, 4.4vw, 4.4rem)` / line-height `1.15` / weight `750`
* `--type-title`:   `clamp(1.65rem, 2.7vw, 2.55rem)` / line-height `1.22` / weight `700`
* `--type-body`:    `clamp(1rem, 1.3vw, 1.25rem)` / line-height `1.65` / weight `400`
* `--type-quote`:   `clamp(1.4rem, 2.2vw, 2rem)` / line-height `1.45` / weight `500`
* `--type-label`:   `clamp(0.72rem, 0.85vw, 0.84rem)` / letter-spacing `0.14em` / mono

### Frame & Print-to-PDF CSS (every slide)

```css
html, body { height: 100%; margin: 0; overflow: hidden; background: var(--bg); color: var(--ink); font-family: var(--font-sans); }
.slide {
  position: fixed; inset: 0; display: none; flex-direction: column;
  justify-content: space-between;
  padding: clamp(36px, 5vh, 64px) clamp(48px, 5.5vw, 112px);
  box-sizing: border-box;
  border-top: 4px solid var(--accent);
}
.slide.active { display: flex; }

@media print {
  @page { size: landscape; margin: 0; }
  html, body { height: auto; overflow: visible; background: #fff; }
  .slide {
    position: static !important; display: flex !important;
    min-height: 100vh; break-after: page; page-break-after: always;
  }
  .deck-nav { display: none !important; }
}
```

* **Visual signature**: crisp `4px` cobalt-blue accent bar along the top edge of
  every slide, subtle light-gray border cards (`1px solid var(--line)`,
  `border-radius: 14px`, `box-shadow: 0 2px 10px rgba(15,23,42,.04)`).
* Top header row: left = chapter pill (`CHAPTER 01` or `ULTRAKB` on cover/closing),
  right = source/document mark (`--muted`, mono).
* Bottom folio row: left = `N / Total` (mono), right = short topic tag.
* **No vertical overflow**: every slide must fit inside `100vh` without clipping.

### Composition rules

Use the full canvas width cleanly — never leave an awkward empty right half:

* **Split (`thesis` / `chapter` / `closing`)**: 2-column CSS grid
  (`grid-template-columns: 1.05fr 0.95fr; gap: clamp(32px, 4vw, 72px); align-items: center;`).
  Left = core conclusion + 2–3 crisp points; Right = a structured white card
  (metric stack, architecture tier diagram built with HTML/CSS flex/grid boxes,
  or spec table). Never put multi-line labels inside `<svg><text>`.
* **Full-width headline (`cover`)**: badge pill + clear title (max 2 lines) +
  one-line executive subtitle + horizontal strip of 3 key metadata cards along
  the lower canvas.
* **Centered focus (`data` / `quote`)**: centered `.inner` (`max-width: min(920px, 78vw)`),
  giant cobalt-blue number (`clamp(3.6rem, 10vh, 7.5rem)`, `white-space: nowrap`)
  or clean pull-quote card with a 4px cobalt left border.
* **Two-column comparison (`compare`)**: 2 equal elevated white cards side by
  side with distinct header badges (e.g., 传统方案 vs 目标架构 / 能力维度对比),
  each holding 3–4 scannable rows.

## Slide grammar (7 permitted `data-type` values)

| `data-type` | Use | Clean Business signature |
|---|---|---|
| `cover`   | First slide: tag + headline + 1-line subtitle + key meta strip | Cobalt badge + crisp dark title + 3 bottom summary pills |
| `chapter` | Section divider: oversized index + chapter title + 1-line scope | Oversized `01`/`02` in cobalt blue + divider rule + scope |
| `thesis`  | One core takeaway + 2–3 supporting points + structured right card | Left conclusion + right white architecture/spec card |
| `quote`   | Key principle / source statement + attribution | Centered white card with 4px cobalt left bar |
| `compare` | Two-column comparison (before/after, A vs B, 3–4 items each) | Two crisp white cards with accent top border |
| `data`    | One standout metric / benchmark + label + 1-line interpretation | Oversized cobalt/teal figure + metric pill + crisp takeaway |
| `closing` | Executive summary / actionable next steps | 3 numbered takeaway cards + clean closing banner |

## Language & density rules (Chinese-first)

* Write in the **same language as the user's intent** (Chinese by default for
  Chinese requests; keep exact product/technical acronyms like KVM, NUMA, HA,
  vSphere, RDMA accurate).
* **Chinese density cap**: keep each slide body to **≤ 90 Chinese characters**
  (or **≤ 4 concise bullet points**, each ≤ 18–22 Chinese characters). Cut
  filler phrases ("本节主要介绍了…", "综上所述…").
* **Specific over generic**: every slide must include concrete facts, numbers,
  component names, or architectural mechanisms from the KB — never empty
  boilerplate.

## Working method

1. **Survey first.** List `concepts/`, `entities/`, and `summaries/`, and read
   `wiki/index.md` to map the KB.
2. **Design an executive arc.** Write a 1-line thesis and an 8–12 step arc
   (context → architecture → key capabilities → data/proof → comparison →
   takeaways), landing at **8–14 slides**.
3. **Read real evidence.** Read the relevant concept/entity/summary pages and
   targeted source slices so every number, component name, and comparison is
   grounded in the KB.
4. **Vary slide types.** Use at least 4 distinct `data-type` values and never
   place 3 consecutive slides of the same `data-type`.
5. **Write `output/decks/<slug>/index.html`** in one `write_file` call with
   inline CSS, `@media print`, keyboard nav (`←`/`→`/`F`/`P`), and clickable
   nav buttons.
6. **Self-check** all 6 invariants below before finishing.

## Failure modes (negative checklist)

1. **External assets / web fonts** — any `http://`, `https://`, `//`, `<link>`,
   `<script src>`, or remote `<img>`. Fails validation.
2. **Wall of text / bullet dump** — > 4 bullets or > ~90 Chinese chars / ~80
   English words on a slide. Split or convert to `compare` / `data`.
3. **Visual monotony** — 3+ consecutive slides with the same `data-type`.
4. **Generic titles** — "背景介绍", "核心功能", "总结". Every slide title must
   state the takeaway (e.g. "内核级自主虚拟化：单集群支撑大规模生产负载").
5. **Overlapping SVG text** — build diagrams with HTML/CSS flex/grid cards;
   never pack multi-word labels into `<svg><text>`.
6. **Cluttered or clipped layout** — content overflows `100vh` or crowds the
   left half while leaving the right half blank.

## Self-check (before reporting back)

1. `output/decks/<slug>/index.html` exists and contains zero external URLs?
2. Includes at least one `data-type="cover"` and one `data-type="closing"`?
3. Total slide count is between 8 and 15?
4. Uses at least 4 distinct `data-type` values with no run of 3+ consecutive same?
5. Includes `@media print` and both keyboard (`←`/`→`/`F`/`P`) and click nav?
6. Every slide fits cleanly within `100vh` with crisp CJK typography and real KB facts?
