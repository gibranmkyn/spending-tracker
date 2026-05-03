# spending-tracker

A personal monthly finance briefing. Parses Indonesian credit-card and bank-billing PDFs, normalises and categorises the transactions, and renders a single self-contained HTML report. Read it like a Stripe annual letter — except for one family.

Two execution paths share the same pipeline and the same Jinja template:
- **Static script** — `python analyze.py` writes a one-shot `output/report.html`.
- **Webapp** — FastAPI at `localhost:8000` with HTMX inline category editing, manual transaction add/delete, and a reactive SVG trend chart.

## Why I built it

Reading three different bank PDFs end-to-end every month, manually pattern-matching merchants to figure out where the money went, was tedious enough that I never actually did it. So I built the thing I wished existed: a single document I read in five minutes, with the drill-down I actually need when something looks off.

I'm putting it up as a portfolio piece because the interesting parts aren't the parsers — they're the small product decisions a stranger has to live with for a year before they show up.

## Quickstart (no bank statements required)

```bash
git clone <this repo> && cd spending-tracker
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python sample.py
open output/report.html
```

That uses `data/sample/transactions.json` — 65 synthetic transactions with realistic Indonesian merchants and categories. Some rows are intentionally uncategorized so you can see the friction the AI feature is built to address.

To run the webapp against the same sample data:

```bash
SAMPLE_DATA=1 .venv/bin/uvicorn app.main:app --port 8000
open http://127.0.0.1:8000
```

## Product decisions worth a second look

These are the calls a recruiter would (probably) ask about.

### 1. Manual category overrides are sacred

Every transaction carries a `category_source` field: `rule` (set by the YAML rule engine) or `manual` (set when the user clicks a category cell). The reload-categories endpoint re-applies rules to `rule`-source rows only — manual overrides survive. Without this distinction, iterating on `categories.yaml` would silently overwrite hand-fixed rows, and the user would stop trusting either system.

### 2. Folder location is the processed-vs-pending signal

Files in `data/statements/cimb/` are ingested every pipeline run = processed. Files in `data/inbox/` are ignored = pending. There's no separate state file, no manifest to keep in sync, no "imported" flag to forget. Moving a file *is* the action; the filesystem is the database for ingestion state.

### 3. One template, two paths

`templates/report.html.j2` renders both the static script and the webapp. A `webapp_mode` flag gates UI affordances that only make sense behind a server (the `+ Add` form). Trying to keep two templates in sync after every visual change is a slow leak — better to gate features than fork the template.

### 4. AI rule-suggestion with a measurable acceptance rate

The chat-with-your-spending box is the most over-done AI portfolio shape — and the existing filter bar already answers those questions faster. Instead, when the user re-categorizes a row that was previously `❓ uncategorized`, Gemini proposes a regex rule for the merchant. One click writes it to `categories.yaml` and recategorizes similar rows. Every suggestion is logged with status (`pending` / `accepted` / `dismissed`), so acceptance rate is the one number that tells you whether the feature is good. Validation gates (regex compiles, matches the source row, category exists) keep slop from reaching the UI. Full write-up in [docs/AI_FEATURE.md](docs/AI_FEATURE.md).

### 5. No Plotly, no chart library

The trend chart is vanilla SVG, ~200 lines, rendered client-side from a JSON blob and reactive to filters. The original Plotly version added 3MB to a 100KB report. The cost of ownership was visible; the reach for a library wasn't worth it.

## Architecture, briefly

```
data/statements/{cimb,bri}/*.pdf  →  parsers/{cimb,bri}.py
data/marketplace/*.json           →  parsers/marketplace.py
                                       ↓
                                   normalize → dedup → categorize
                                                          ↓
                                           manual transactions (bypass categorize)
                                                          ↓
                                                   build_report
                                                          ↓
                                                report.html.j2
```

Parsers return `(transactions, audit_dict)`. Normalize nets debit+credit reversal pairs and sets the sign convention (`amount_idr > 0` is spend). Dedup matches marketplace exports against credit-card rows by amount+date and keeps the richer marketplace row. Categorize applies regex rules from `categories.yaml` in order — first match wins.

## Bring your own bank

The parsers in `parsers/` are tuned to specific Indonesian bank statement formats (CIMB, BRI). To use this against a different bank, copy `parsers/cimb.py` as a template — it's ~120 lines, pdfplumber-based — and wire it into `app/state.py:_seed` and `analyze.py`. The rest of the pipeline (normalize, categorize, report) is bank-agnostic.

`categories.yaml` ships with rules tuned to one family's spending. Edit freely; the rule engine is just regex with first-match-wins.

## Configuration

Copy `.env.example` to `.env` and fill in the values you have:

```
GEMINI_API_KEY=...      # optional — enables the AI rule-suggestion feature
BRI_PDF_PASSWORD=...    # only needed if you have BRI statements
```

Without `GEMINI_API_KEY`, the app behaves identically minus the suggestion toast — no degraded UX, no warning banner. Without `BRI_PDF_PASSWORD`, the BRI parser raises a clear error if you point it at a BRI PDF.

## Publishing this repo

Bank PDFs, the SQLite DB, and your real `.env` are all gitignored. Before pushing to a public remote, run `./scripts/check_publishable.sh` — it greps for known leak patterns and exits non-zero if it finds any. Full checklist in [docs/PUBLISHING.md](docs/PUBLISHING.md).

## What's not done

- The webapp and static script paths have minor pipeline divergence (`app/state.py` doesn't yet run dedup; `analyze.py` does). The right end-state is a single `ingest()` they both call.
- Rule-suggestion eval is acceptance-rate only. A judge that grades whether the *category* was correct (not just whether the regex was accepted) is the obvious next step.
- The `categories.yaml` taxonomy is hand-tuned for one family's spending. Onboarding a new user requires editing that file by hand. A "starter taxonomy + suggest as you go" flow would lower the cliff.

## Layout

```
spending-tracker/
├── analyze.py                    # static-report entry point
├── sample.py                     # quickstart entry point (synthetic data)
├── app/                          # FastAPI webapp + DB layer + AI suggestion
├── parsers/                      # one module per bank / marketplace
├── templates/                    # Jinja templates (single shared report)
├── data/
│   ├── sample/                   # synthetic dataset for the quickstart
│   ├── statements/{cimb,bri}/    # real PDFs go here
│   ├── marketplace/              # real Shopee/Tokopedia exports go here
│   └── inbox/                    # drop unsorted files here
├── docs/                         # feature decision write-ups
├── categories.yaml               # regex → category, first match wins
├── CLAUDE.md                     # working notes (Claude Code prompt context)
└── DESIGN.md                     # design system (typography, color, motion)
```

## License

Personal project, no license attached. Fork it, gut it, take what's useful.
