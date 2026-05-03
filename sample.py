"""Quickstart entry point: render the report from synthetic sample data.

Designed for first-time visitors — clone the repo, install requirements,
run `python sample.py`, open `output/report.html`. No bank PDFs required.

The sample dataset lives at `data/sample/transactions.json` and has ~65 rows
spanning Mar-May 2026. A few rows intentionally
fall through `categories.yaml` so you can see the `❓ uncategorized` bucket
that the AI rule-suggestion feature is designed to address.
"""
from __future__ import annotations

import json
from pathlib import Path

from normalize import to_dicts
from categorize import load_rules, categorize, UNCATEGORIZED
from report import build_report

ROOT = Path(__file__).resolve().parent
SAMPLE_FILE = ROOT / "data" / "sample" / "transactions.json"
OUT = ROOT / "output" / "report.html"


def main() -> int:
    raw = json.loads(SAMPLE_FILE.read_text())
    rows = to_dicts(raw)
    # Sample data is already canonical (signed amounts, no CR pairs to net)
    # so we skip the normalize step that real bank parsers feed into.

    rules = load_rules(str(ROOT / "categories.yaml"))
    rows = categorize(rows, rules)

    uncat = sum(1 for r in rows if r["category"] == UNCATEGORIZED)
    cats = len({r["category"] for r in rows})
    print(f"Loaded {len(rows)} sample transactions across {cats} categories "
          f"({uncat} uncategorized — re-categorize one in the webapp to see "
          f"the AI rule-suggestion feature).")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    build_report(rows, audits=[], out_path=OUT)
    print(f"Wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
