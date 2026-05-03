# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Personal monthly finance briefing for one family. Parses Indonesian credit-card and bank-billing PDFs, normalises and categorises the transactions, and renders a single self-contained HTML report. Two execution paths share the same pipeline and the same Jinja template (`templates/report.html.j2`):

1. **Static script** — `analyze.py` writes a one-shot `output/report.html`.
2. **Webapp** — FastAPI at `http://127.0.0.1:8000` with HTMX inline category editing, manual transaction add/delete, and a reactive SVG trend chart.

The webapp's state lives in memory (`app/state.py`), populated once at startup by re-running the same parse/normalize/categorize pipeline plus loading manual rows from disk. Manual category overrides made through the UI are lost on server restart, by design. **User-entered (manual) transactions are persisted** to `data/manual_transactions.json` and survive restart.

## Folder layout & file routing

```
familyfinancials/
├── data/                            ← all USER-OWNED inputs (read by the pipeline)
│   ├── inbox/                       ← "not yet processed" — drop ambiguous files here
│   ├── statements/
│   │   ├── cimb/                    ← CC_Statement_*.pdf (CIMB)
│   │   └── bri/                     ← *_Billing_Statement_*.pdf (BRI)
│   ├── marketplace/                 ← shopee_orders.json, tokopedia_orders.json
│   └── manual_transactions.json     ← user-entered rows (managed by manual.py; do not edit by hand unless you know the schema)
├── output/                          ← DERIVED outputs only: report.html, transactions.csv, uncategorized.csv
├── app/   parsers/   templates/
└── analyze.py  manual.py  normalize.py  categorize.py  dedup.py  report.py  ...
```

**Processed-vs-not signal is the folder location.** A file in `data/<category>/` is ingested by every pipeline run = processed. A file in `data/inbox/` is ignored by the pipeline = pending.

### File routing rules

When the user hands you a file, match it against this table and place it directly in the destination. If unsure, place it in `data/inbox/` and ask.

| Filename pattern | Destination | Parser |
|---|---|---|
| `CC_Statement_*.pdf` | `data/statements/cimb/` | `parsers/cimb.py` |
| `*_Billing_Statement_*.pdf` | `data/statements/bri/` | `parsers/bri.py` |
| `shopee_orders.json` | `data/marketplace/` | `parsers/marketplace.py:parse_shopee` |
| `tokopedia_orders.json` | `data/marketplace/` | `parsers/marketplace.py:parse_tokopedia` |
| Anything else | `data/inbox/` (ask user) | — |

After moving a file, re-run `analyze.py` (or restart uvicorn) to ingest it.

## Common commands

```bash
# Install
.venv/bin/pip install -r requirements.txt

# Static report (reads data/, writes output/report.html + output/transactions.csv)
.venv/bin/python analyze.py
# or:  .venv/bin/python analyze.py --data-dir data --out output/report.html

# Webapp (templates auto-reload; Python changes need a restart)
.venv/bin/uvicorn app.main:app --port 8000 --log-level info

# Smoke test — generates a synthetic report, asserts ~17 structural checks
.venv/bin/python report.py
```

`report.py`'s `__main__` is the test harness — run it after any change to the template or the data-context builder. All checks must pass before declaring work done.

## Pipeline (left to right)

```
data/statements/{cimb,bri}/*.pdf  →  parsers/{cimb,bri}.py
data/marketplace/*.json           →  parsers/marketplace.py
parsers/city_hb.py                →  synthetic installments (no file input)
                                       ↓
                                   normalize.py  →  dedup.py  →  categorize.py
                                                                       ↓
                                            data/manual_transactions.json (load_manual, bypasses categorize)
                                                                       ↓
                                                       report.build_report_context()
                                                                       ↓
                                                       templates/report.html.j2
```

- **parsers/**: each parser returns `(transactions, audit_dict)`. CC PDFs use `pdfplumber` + `pikepdf`. Marketplace exports (`shopee_orders.json`, `tokopedia_orders.json`) are JSON (single file per source).
- **normalize.py**: nets CR-paired duplicates (a credit and a debit of the same amount on the same merchant within ±3 days are both dropped — these are merchant reversals). Sets the sign convention: `amount_idr > 0` is spend, `< 0` is a standalone refund. `PAYMENT-THANK YOU` rows survive as negatives and are filtered out of spend totals via category `_payment`.
- **dedup.py**: matches marketplace rows against CC rows by amount+date (±5 days) and merchant keyword. Matched: drop the CC row, keep the richer marketplace row. Unmatched marketplace rows are also dropped (paid via e-wallet/transfer, out of scope).
- **categorize.py**: applies regex rules from `categories.yaml` in order — first match wins. Categories starting with `_` are bookkeeping buckets (`_payment`, `_fee`, `_rebate`) that the report excludes from spending views. The `❓ uncategorized` fallback is the signal to add a new YAML rule.
- **manual.py**: persists user-entered rows to `data/manual_transactions.json`. Loaded by both paths AFTER categorize because manual rows already carry a user-chosen `category` and `category_source="manual"` — they bypass the rule engine.

## Categorization model — manual overrides

Each transaction carries a `category_source` field:

- `"rule"` — assigned by the YAML rule engine. Re-runnable.
- `"manual"` — set when the user clicks a category cell and picks a different value, OR when the row was added through the manual-transaction form. **Sacred — never overwritten by the rule engine.**

The `POST /reload-categories` endpoint re-reads `categories.yaml` and re-applies rules to `rule`-source rows only. Manual overrides survive. This is the supported workflow for iterating on `categories.yaml` while preserving hand-fixed rows.

## Manual transactions (user-entered spending)

Lives in `data/manual_transactions.json`. Created lazily on first add. CRUD via:

- **UI**: `+ Add` popover in the sticky filter bar (webapp only); delete `✕` button revealed on hover for manual rows.
- **HTTP**: `POST /transactions` (form-encoded fields), `DELETE /transactions/{id}`.
- **Module**: `manual.py:append_manual / delete_manual / load_manual`.

Manual rows carry `source="manual"` and `category_source="manual"`. They skip `normalize`, `dedup`, and `categorize` because they're already canonical.

## Webapp ↔ static-script divergence (gotcha)

`analyze.py` runs the **full** pipeline including `marketplace` parsing and `dedup`. `app/state.py` currently loads **only** `cimb` and `bri` parsers and skips dedup. If you're touching ingestion, port the missing steps to `app/state.py` rather than diverging further. The right end-state is a single `ingest()` function used by both paths; that hasn't been refactored yet.

## Template

`templates/report.html.j2` is a single self-contained file (HTML + inline `<style>` + inline `<script>`) shared by both paths. Current shape:

- **No TOC, no editorial sidebar.** Single-column layout, max-width 1080px.
- **Always-sticky filter bar at the top** (`position: sticky; top: 0`). Contains: search input, two `<details>` dropdown filters (Month, Category), an `+ Add` dropdown form (gated on `webapp_mode`), summary line, Reset button.
- **Filter dropdowns are multi-select via checkboxes.** "All" is special: selecting it clears specifics; selecting any specific unticks "All"; deselecting the last specific snaps back to "All".
- **Vanilla SVG trend chart**, rendered client-side from a `<script type="application/json" id="trend-data">` blob and reactive to filters. Category/search filters reduce the bars; month chips dim non-selected bars. The latest month is rendered with a hatched fill + "through MMM DD" caption when data ends before month-end (mid-cycle run signal).
- **Transaction table**, compact density (no toggle), default sort = date asc (oldest first). Months in the dropdown also list oldest → newest.
- **HTMX glue** for inline category editing → row partial in `templates/partials/tx_row.html.j2`. Manual rows get a small `manual` badge and a `✕` delete button (hover-reveal).
- **Audit section** is hidden entirely unless at least one statement is flagged. Only flagged rows render.
- The Plotly dependency was removed; do not reintroduce it. Charts are vanilla SVG.

`DESIGN.md` is the canonical source for typography, colour, spacing, and anti-slop guardrails. Read it before changing visual styling.

## Data conventions

- Currency is IDR (Indonesian Rupiah). Amounts are floats, formatted via `report._fmt_idr` (e.g., `Rp 1,234,567`).
- Dates are ISO `YYYY-MM-DD` strings in transaction dicts; `ym` is `YYYY-MM`.
- Stable transaction `id` is a 16-char prefix of `sha256(source_file|line_no|date|amount|description)` — generated in `app/state.py:_stable_id` for parsed rows. Manual rows use `uuid.uuid4().hex[:16]`.
- `webapp_mode` (kwarg to `build_report_context`) gates UI affordances that only make sense when a server is behind them (e.g. the `+ Add` form). Defaults `False` for the static path.
