# AI rule-suggestion — design write-up

This is the decision trail behind the one AI feature in the project. The write-up is here, rather than in the README, because the *trail* is the interesting bit — the feature itself is small.

## The friction it kills

`categories.yaml` is regex rules, first match wins. When a transaction's description doesn't match any rule, it falls through to `❓ uncategorized`. The fix is to open `categories.yaml`, write a new pattern, save, and re-run categorization. Each fix is small, but they pile up and they break the user's flow — you went into the report to read it, not to maintain a regex file.

The friction isn't volume — it's context-switch. So the feature has to live where the user already is.

## What I rejected

**Chat with your spending.** ("How much did I spend on coffee last month?") The existing sticky filter bar — search + month + category — already answers those questions faster than typing into an LLM. It's also the most over-done AI portfolio shape right now. Building it would make the product worse and make the portfolio piece weaker.

**LLM as the primary categorizer.** Replace `categories.yaml` with "ask the LLM for every row." Cheaper LLMs make this feasible, but it inverts the trust model: now every category is opaque, every re-run costs money, and the user can't reason about *why* something landed where it did. The YAML file is auditable; an LLM call isn't. So the LLM should *propose new YAML rules*, not replace the YAML.

**Batch "review uncategorized" button.** Click once, get N suggestions, approve all. Worse demo, worse signal — most users won't click it because they don't know it's there. The high-leverage moment is when the user has *just* told the system a row was wrong; that's when they care.

## What it does

1. User clicks an `❓ uncategorized` cell in the table and picks a category from the dropdown.
2. The server saves the manual override (existing behaviour).
3. If `GEMINI_API_KEY` is set: send the row's description, the chosen category, and a sample of other currently-uncategorized rows to Gemini, and ask for a regex pattern.
4. Validate the response: regex must compile, must match the source description, category must already exist in the user's taxonomy.
5. Render the row swap *and* an HTMX out-of-band toast: *"Suggested rule: `STARBUCKS` → ☕ eat out. Would also categorize 3 other uncategorized rows. [Apply] [Skip]"*
6. Apply writes the rule to `categories.yaml` under an `# --- ai-suggested ---` marker (preserving user comments and ordering above) and re-runs categorization on `rule`-source rows. Manual overrides are never touched.
7. Every suggestion is logged with status (`pending` / `accepted` / `dismissed`).

## Archetype, autonomy, levers

Useful to name explicitly because these are the conversations a PM should be ready to have.

- **Archetype:** suggest-and-confirm.
- **Autonomy level:** low. The model proposes; the user accepts. No silent writes to `categories.yaml`.
- **Six Levers configuration:** the levers I leaned on were **constrained output** (regex must compile and match), **cheap fallback** (no key → no suggestion, app behaves identically), and **measurable acceptance** (every suggestion is a labelled training datum for free).

This isn't an agent. It's a small inference call wrapped in three validation gates and one DB row of telemetry.

## Validation gates

Three checks, in order. Each one rejects entire classes of slop:

1. **Regex compiles.** Catches malformed patterns. The model occasionally returns Python-flag syntax like `(?i)`; the YAML format doesn't support inline flags, so we drop those.
2. **Regex matches the source description.** Catches the failure mode where the model proposes a clever-looking pattern that doesn't actually catch the row the user just fixed. Rare, but easy to check.
3. **Category exists in the taxonomy.** Catches hallucinated categories — the model occasionally invents a sensible-sounding bucket like `🍿 entertainment` that the user doesn't have.

A suggestion that fails any of these is silently dropped — no toast. The user sees no degraded experience.

## Graceful degrade

The feature is gated on `GEMINI_API_KEY` being set, with a lazy import of `google-genai`. Three desirable properties:

- The app starts and works fully without the key. Cloning the repo and running `python sample.py` doesn't require a Google account.
- No warning banner, no "AI features disabled" UI. The feature is invisible when off, which is the correct UX for a feature that's optional and additive.
- Failures (network, JSON parse, validation) fall through to the same no-toast path. Users never see "the AI failed" — they see the system not making suggestions.

## The metric

`SELECT status, COUNT(*) FROM rule_suggestions GROUP BY status` — exposed as `db.suggestion_acceptance_rate()`.

Acceptance rate is the right top-line number because:

- It compresses many sub-failures (bad regex, wrong category, redundant suggestion) into one signal.
- It's labelled by the user *for free* — every Apply / Skip click is a high-quality datum.
- It moves: a worse model, a worse prompt, a worse taxonomy all push it down. A better one pushes it up.

What it doesn't tell you: whether the *category* was right (the user might Apply a regex that's correct for a different category). For that you'd want a second metric — % of accepted rules later edited or removed by the user — but that requires retention data this app doesn't yet track.

## What I'd do next

In rough priority:

1. **A held-out eval set.** Hand-label ~50 currently-uncategorized rows with the correct (regex, category) pairs. Run the suggester offline against the set. Measure pattern-match rate against the held-out regexes. Lets me iterate on the prompt without burning user trust.
2. **A judge for category correctness.** A second LLM call grades whether the proposed category fits the row, given the taxonomy. Catches the failure mode acceptance rate misses.
3. **Suggest-on-import.** When a new statement is uploaded with a high uncategorized count, run the suggester in batch and surface the top-N rules (by `match_count`) as a single panel before the user even opens the table.
4. **Make the regex more user-editable.** Right now Apply writes the suggestion verbatim. Adding a one-line edit field on the toast would let the user tighten or broaden a suggested pattern before saving — turns the model's output into a starting point, not a take-it-or-leave-it.

## What's in the code

- `app/ai_suggest.py` — the Gemini call and validation gates.
- `app/rules.py` — the categories.yaml writer.
- `app/main.py` — the route hook (`POST /tx/{tx_id}/category` returns the toast OOB) and the apply/dismiss endpoints.
- `app/db.py` — the `rule_suggestions` table and helpers.
- `templates/partials/rule_suggestion.html.j2` — the toast.

Total surface: ~250 lines of Python plus a 30-line template. The smallness is the point — most of the work was figuring out which lines *not* to write.
