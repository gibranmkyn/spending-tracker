"""Append AI-suggested rules to categories.yaml.

We don't round-trip through PyYAML because that would strip the user's careful
section comments and formatting. Instead we append plain-text lines under a
clearly-marked auto-suggested section at the end of the file. New rules land
last in match order — which is correct, since they're proposed for rows no
existing rule matched.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

_MARKER = "# --- ai-suggested ---"


def append_rule(yaml_path: Path, *, pattern: str, category: str) -> None:
    """Append a single rule to categories.yaml under the ai-suggested section."""
    text = yaml_path.read_text()
    if not text.endswith("\n"):
        text += "\n"

    rule_line = f"  - {{pattern: {_yaml_quote(pattern)}, category: {_yaml_quote(category)}}}  # added {date.today().isoformat()}\n"

    if _MARKER in text:
        yaml_path.write_text(text + rule_line)
        return

    section = f"\n  {_MARKER}\n  # Rules below were proposed by Gemini and accepted by the user.\n  # Reorder them up the file if you want them to take priority over earlier rules.\n{rule_line}"
    yaml_path.write_text(text + section)


def _yaml_quote(s: str) -> str:
    """Single-quote a YAML scalar, doubling embedded single-quotes."""
    return "'" + s.replace("'", "''") + "'"
