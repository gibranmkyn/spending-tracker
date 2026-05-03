#!/usr/bin/env zsh
# Move bookmarklet-downloaded marketplace JSONs from ~/Downloads → data/marketplace/
set -euo pipefail
cd "$(dirname "$0")"

DOWNLOADS="$HOME/Downloads"
DEST="data/marketplace"
mkdir -p "$DEST"

moved=0
for f in "$DOWNLOADS"/shopee_*orders.json "$DOWNLOADS"/tokopedia_*orders.json; do
  [[ -f "$f" ]] || continue
  base=$(basename "$f")
  echo "→ $base"
  mv -f "$f" "$DEST/$base"
  moved=$((moved + 1))
done

if (( moved == 0 )); then
  echo "Nothing to move. Run the bookmarklets first."
  exit 0
fi

echo "\n✓ Moved $moved file(s) into $DEST/"
echo "Run: .venv/bin/python analyze.py"
