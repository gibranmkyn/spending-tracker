# Design System — Family Financials

## Product Context
- **What this is:** A monthly HTML briefing summarising spend across the family's credit-card and bank statements. Generated once a month from PDFs, opened in a browser, read top-to-bottom, archived.
- **Who it's for:** The family (~2 readers). Not customers, not stakeholders.
- **Project type:** Static document, not a live dashboard. Treat it as a personal version of an FT market wrap or a Stripe annual letter — except the hero data section is a pro-dashboard transaction explorer for drill-down.
- **Why it exists:** Reconcile statements, spot anomalies, see where the month went. Trust matters more than delight.

## Aesthetic Direction
- **Direction:** Editorial / Quiet Money. Document-first, dashboard-second.
- **Decoration level:** Minimal. No card shadows, no gradients, no decorative blobs. Hairline rules separate sections.
- **Mood:** Considered. Slightly serious. The opposite of crypto-app or Bootstrap-admin energy. FT/Bloomberg/Stripe Atlas, not Robinhood.
- **Reference points:** FT data pages, Stripe Annual Letter, Lunch Money rankings, Linear's data tables, Bloomberg Terminal (numerics), HSBC Premier statements (restraint).

## Typography
- **Display/Hero:** **Fraunces** (variable, opsz). Used for the hero number, section H2s, and any moment that should feel printed. opsz scales optical size with font-size — set `font-variation-settings: "opsz" 144` for hero.
- **Body/UI:** **Inter Tight**. Tighter than Inter, dense without losing clarity. Used for paragraphs, labels, table cells.
- **Numbers (data):** **JetBrains Mono** with `font-variant-numeric: tabular-nums`. Every IDR amount aligns vertically.
- **Loading:** Google Fonts CDN via `<link>` (Bunny Fonts as a privacy-preserving alternative). Fallback stack: `ui-serif, Georgia, serif` for display, `ui-sans-serif, system-ui, sans-serif` for body, `ui-monospace, "SF Mono", monospace` for data.
- **Scale:**
  - hero: 5rem / 80px (Fraunces, weight 400, opsz 144)
  - h1: 2rem / 32px (Fraunces, weight 500)
  - h2: 1.375rem / 22px (Fraunces, weight 500)
  - h3: 1rem / 16px (Inter Tight, weight 600, all-caps, letter-spacing 0.06em)
  - body: 0.9375rem / 15px (Inter Tight, weight 400, line-height 1.55)
  - small / caption: 0.8125rem / 13px
  - data: 0.875rem / 14px (JetBrains Mono, weight 400, tabular-nums)
  - micro / label: 0.6875rem / 11px (Inter Tight, weight 600, all-caps, letter-spacing 0.08em)

## Color
- **Approach:** Restrained. Five colours total. Colour = signal, not decoration.
- **Paper (background):** `#FAF8F4` — warm off-white, low-glare. Avoids the clinical pure-white admin-template feel.
- **Surface (table rows, sidebar):** `#FFFFFF`
- **Ink (primary text):** `#1A1A1A`
- **Muted ink (secondary text, captions):** `#6B6862`
- **Hairline (rules, table borders):** `#E8E2D6`
- **Accent — spend (debits, over-budget, warning):** `#B23A1F` — warm red, not the hot Bootstrap red.
- **Accent — refund (credits, under-budget):** `#2F6B3F` — muted forest green.
- **Accent — chart neutral:** `#1A1A1A` at 80% opacity for bars; mean line uses `#B23A1F`.
- **Audit flag:** `#B23A1F` text + `#FCEFEA` row background.
- **No** purples, no blue, no rainbow. Categories in lists/charts use ink at varied opacities (100/80/65/50/35), not unique hues.

## Spacing
- **Base unit:** 4px.
- **Density:** Comfortable for reading, compact for tables.
- **Scale:** 2(2) 4(4) 8(8) 12(12) 16(16) 24(24) 32(32) 48(48) 64(64) 96(96)
- **Vertical rhythm between sections:** 64px desktop / 48px mobile.
- **Reading width (article column):** 760px max. Tables and explorers can break out to 1080px.

## Layout
- **Approach:** Document with a sticky sidebar TOC on desktop, top chip nav on mobile.
- **Grid:** Two-column on ≥1024px (200px TOC + content). Single column below.
- **Max content width:** 1080px outer, 760px reading column for prose.
- **Border radius:** 0 on cards/sections (no rounded card boxes). 2px on filter chips and badges.
- **No box-shadows.** Section separation is hairline rules `1px solid #E8E2D6` and whitespace.

### Sticky filter strip
The filter bar (search + month / category chips + summary + reset) lives in a fixed top strip that appears only after the hero scrolls out of the viewport, via an IntersectionObserver on `#headline`. This preserves the calm, document-first first impression and gives persistent filter access wherever the user is scrolled to. The density toggle stays inline with the Transactions section header (it controls table appearance only, not filtering).

## Motion
- **Approach:** Minimal-functional. The report is a document — it should not animate.
- **Easing:** `ease-out` for filter chip toggles only.
- **Duration:** 120ms for chip / hover state changes. Nothing else moves.

## The Transaction Explorer (Pro Dashboard Pattern)

This is the one section that breaks from the document feel and behaves like a tool. Keep it in the same design language but treat the interactions like Linear / Notion / Stripe Dashboard.

**Behaviour requirements:**
- Sticky filter bar at the top of the section (sticks to viewport top while the table scrolls).
- **Search input:** live filter on description + merchant + category. Focus shortcut: `/`.
- **Month chips:** multi-select. "All" chip default-on; clicking a specific month deselects "All".
- **Category chips:** multi-select. Categories rendered without emoji prefix in the chips (cleaner) but kept in the table cells.
- **Sort:** click column header (Date, Merchant, Category, Amount). Indicator arrow on active column. Default: date desc.
- **Sticky thead** while scrolling the table.
- **Live summary line:** "Showing X of Y · Rp Z" updates as filters change.
- **Empty state:** "No transactions match these filters" + "Reset" link.
- **Density toggle:** "Comfortable / Compact" pill at the right edge of the filter bar.
- **Keyboard:** `/` focus search, `Esc` clear search, `c` clear all filters.
- **URL hash sync:** `#tx?m=2026-04&cat=Groceries&q=indomaret` — bookmarkable filter state.
- **Row interaction:** hover row gets `#FAF8F4` background, no shadow / no transform.

**Anti-pattern guardrails:**
- No filter dropdowns hidden behind icons. All filters visible in the bar.
- No pagination. Render all rows; let the browser handle scroll. The table is virtualised by browser layout, not by JS.
- No row striping (banded rows). Hairlines only.

## Charts (Plotly restyling)

The current chart palette is the loudest source of slop. Restyle:

- **Trend chart:** drop the stacked-by-category rainbow. One bar series in `rgba(26,26,26,0.78)` showing monthly totals; mean line in `#B23A1F` (1px dashed). No second axis, no legend.
- **Category mix:** drop the donut. Replace with a server-rendered HTML ranked bar list (each row: category name + bar fill in ink-at-opacity + IDR + percent). Reads better, no Plotly weight.
- **Top merchants:** keep the table-like ranking but render as a bar list (same component as category mix). Bar widths proportional to share of latest-month spend.

## Anti-Slop Checklist
Things that must NOT appear in this report:
- Border-left coloured stripes on cards
- Multiple competing accent colours (more than 2 chromatic accents on screen at once)
- Box-shadows on cards / sections
- Gradient buttons or gradient backgrounds
- Icon-in-coloured-circle KPI cards
- Centred-everything hero blocks
- Rainbow Plotly defaults (`#4361ee, #f72585…`)
- Bubbly border-radius mixed across sizes (10/8/12/99 in the same view)
- Inter / Roboto / Arial as the only typeface
- Emoji as the primary differentiator in section headers (emoji in YAML category names is fine; in section H2 titles it isn't)

## Decisions Log
| Date | Decision | Rationale |
|------|----------|-----------|
| 2026-05-02 | Initial design system | Reframed as document, not dashboard. Editorial frame + pro-dashboard transaction explorer. Restrained five-colour palette, three-typeface system (Fraunces / Inter Tight / JetBrains Mono). Replaced donut + rainbow trend with single-colour bars and ranked bar lists. |
| 2026-05-02 | Filter bar promoted to sticky-after-hero | The trend chart became reactive; the filters were buried at the bottom of the page. Sticky-after-hero gives persistent access without disrupting the editorial first impression. |
