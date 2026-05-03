#!/usr/bin/env bash
# Pre-publish leak check. Run before `git init`, before any `git push`, and any
# time you've pasted real data into the repo.
#
# Greps tracked-or-trackable files (i.e. anything not in .gitignore) for
# patterns that historically indicated personal data: bank PDFs, SQLite DBs,
# password values, and known real usernames. Exits 1 if any hit is found.
set -euo pipefail
cd "$(dirname "$0")/.."

fail=0

# Files that would get tracked by `git add -A`. Excludes .gitignore'd paths.
# We use `git check-ignore` if a repo is initialised; otherwise fall back to
# `find` minus the venv.
if [ -d .git ]; then
  files=$(git ls-files --others --cached --exclude-standard)
else
  files=$(find . -type f \
    -not -path './.venv/*' \
    -not -path './.git/*' \
    -not -path './__pycache__/*' \
    -not -path '*/__pycache__/*' \
    -not -path './output/*' \
    -not -path './data/familyfinancials.db*' \
    -not -path './data/statements/*' \
    -not -path './data/marketplace/*' \
    -not -path './data/inbox/*' \
    -not -path './data/manual_transactions.json' \
    -not -path './.env')
fi

# 1. No bank statement PDFs anywhere.
if echo "$files" | grep -E '\.pdf$' >/dev/null; then
  echo "FAIL: PDF file would be tracked:"
  echo "$files" | grep -E '\.pdf$' | sed 's/^/  /'
  fail=1
fi

# 2. No SQLite DB.
if echo "$files" | grep -E '\.db(-shm|-wal)?$' >/dev/null; then
  echo "FAIL: SQLite DB file would be tracked:"
  echo "$files" | grep -E '\.db(-shm|-wal)?$' | sed 's/^/  /'
  fail=1
fi

# 3. No real marketplace exports outside data/sample/.
real_marketplace=$(echo "$files" | grep -E 'shopee.*orders\.json|tokopedia.*orders\.json' || true)
if [ -n "$real_marketplace" ]; then
  echo "FAIL: marketplace order JSON would be tracked:"
  echo "$real_marketplace" | sed 's/^/  /'
  fail=1
fi

# 4. No content matching known leak patterns. Edit this list as you discover
#    new sensitive strings. Order matters: more-specific patterns first.
leak_patterns=(
  '24Sep1997'           # historical BRI password
  '320753507'           # historical Shopee numeric ID
  '3426514'             # historical Tokopedia numeric ID
)
scan_files=$(echo "$files" | grep -v '^./scripts/check_publishable.sh$' || true)
for pat in "${leak_patterns[@]}"; do
  hits=$(echo "$scan_files" | xargs -I{} grep -lF "$pat" {} 2>/dev/null || true)
  if [ -n "$hits" ]; then
    echo "FAIL: leak pattern '$pat' found in:"
    echo "$hits" | sed 's/^/  /'
    fail=1
  fi
done

if [ $fail -eq 0 ]; then
  echo "OK: no known leak patterns found in tracked files."
fi
exit $fail
