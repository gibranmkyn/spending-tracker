"""Apply categories.yaml regex rules to transactions."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

UNCATEGORIZED = "❓ uncategorized"


def load_rules(yaml_path: str | Path) -> list[tuple[re.Pattern, str]]:
    raw = yaml.safe_load(Path(yaml_path).read_text())
    out = []
    for rule in raw["rules"]:
        out.append((re.compile(rule["pattern"], re.IGNORECASE), rule["category"]))
    return out


def categorize_one(description: str, rules: list[tuple[re.Pattern, str]]) -> str:
    for pat, cat in rules:
        if pat.search(description):
            return cat
    return UNCATEGORIZED


def categorize(transactions: list[dict], rules: list[tuple[re.Pattern, str]]) -> list[dict]:
    for t in transactions:
        t["category"] = categorize_one(t["description"], rules)
    return transactions
