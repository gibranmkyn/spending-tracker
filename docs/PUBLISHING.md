# Publishing this repo safely

This repo is set up so that a `git init && git add -A` does not commit any of your real financial data. Verify before you push.

## What's protected

`.gitignore` excludes:

- `data/*` (everything under `data/`) — except `data/sample/` (the synthetic dataset).
- `*.pdf`, `*.db`, `*.db-shm`, `*.db-wal` — bank statements and the SQLite store.
- `.env` — your real API keys and the BRI PDF password.
- `output/`, `.venv/`, `__pycache__/`.

What that means in practice: bank PDFs you drop in `data/statements/`, marketplace exports in `data/marketplace/`, and the `data/familyfinancials.db` the webapp creates all stay on your machine.

## Pre-flight check

Run before `git init`, before any `git push`, and any time you've pasted real data anywhere:

```bash
./scripts/check_publishable.sh
```

The script greps everything that *would* be tracked for known leak patterns (historical passwords, real usernames, real PDFs, the SQLite DB) and exits non-zero if it finds anything. It runs in a fresh repo too — it doesn't require a `.git` to exist.

When you discover a new sensitive string, add it to the `leak_patterns` array near the bottom of the script.

## Manual checklist

The script is conservative — it catches what we've seen leak before. Before publishing, also eyeball:

1. **`.env`** — is it gitignored? (`git check-ignore .env` should print `.env`.)
2. **`bookmarklets/install.html`** — this is a regenerated file. After editing `bookmarklets/*.js`, run `python bookmarklets/build.py` so the install file matches the (sanitized) sources.
3. **`categories.yaml`** — the regex rules reflect *your* spending. They're not credentials, but they leak which merchants you frequent. Decide whether you're OK shipping them. The defaults shipped here are tuned for one Indonesian family; replace if you don't want yours public.
4. **`CLAUDE.md`** and **`RUNBOOK.md`** — these are working notes you originally wrote for yourself. They don't contain credentials anymore, but they may still mention names or owner labels you'd rather not publish. Skim before pushing.
5. **Git history** — if you've already committed real data in earlier commits, `.gitignore` doesn't retroactively remove it. Use `git filter-repo` (preferred) or `git filter-branch` to scrub history before pushing to a remote.

## What to do if you leak something

1. Rotate any credential that was exposed (API keys, BRI password, etc.).
2. Scrub git history with `git filter-repo --path <leaked-file> --invert-paths`.
3. Force-push to overwrite the remote — and accept that anything that was on a public remote may have been scraped already.

The cheapest fix is the one you don't have to do. Run the pre-flight check.
