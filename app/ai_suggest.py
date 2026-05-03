"""Gemini-backed rule suggestion for the inline category-edit flow.

When the user re-categorizes a row that was previously `❓ uncategorized`, this
module proposes a regex pattern that captures similar future rows. Output is
strictly validated: the pattern must compile, must match the source row, and
the chosen category must already exist in the user's taxonomy.

Graceful degrade: if `GEMINI_API_KEY` is unset or `google-genai` is not
installed, `is_enabled()` returns False and the rest of the app behaves
identically to a Gemini-free build.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

_MODEL = "gemini-2.5-flash"

_SYSTEM = (
    "You propose regex rules for an Indonesian credit-card transaction categorizer. "
    "Given one transaction the user just hand-categorized, output a case-insensitive "
    "regex pattern that captures the merchant/keyword for similar future rows — "
    "broad enough to match variants the bank prints (extra spaces, location codes, "
    "city suffixes, payment-processor prefixes like MIDTRANS or DOKU), narrow enough "
    "to avoid false positives across other categories. Prefer ALL CAPS literals (the "
    "descriptions are upper-case), use `\\b` boundaries when a short word would "
    "otherwise collide. Do not anchor with `^` or `$` unless the row clearly needs it."
)


def is_enabled() -> bool:
    if not os.getenv("GEMINI_API_KEY"):
        return False
    try:
        import google.genai  # noqa: F401
    except ImportError:
        return False
    return True


def suggest_rule(
    *,
    description: str,
    chosen_category: str,
    available_categories: list[str],
    sample_uncategorized: list[str],
) -> dict[str, Any] | None:
    """Call Gemini for a rule suggestion. Returns None on any failure.

    The returned dict has keys: pattern, category, reasoning. The pattern is
    guaranteed to compile and to match `description` (case-insensitive).
    """
    if not is_enabled():
        return None

    try:
        from google import genai
        from google.genai import types
    except ImportError:
        return None

    user_prompt = _build_prompt(
        description=description,
        chosen_category=chosen_category,
        available_categories=available_categories,
        sample_uncategorized=sample_uncategorized,
    )

    schema = {
        "type": "object",
        "properties": {
            "pattern": {"type": "string"},
            "category": {"type": "string"},
            "reasoning": {"type": "string"},
        },
        "required": ["pattern", "category", "reasoning"],
    }

    try:
        client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        resp = client.models.generate_content(
            model=_MODEL,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=_SYSTEM,
                response_mime_type="application/json",
                response_schema=schema,
                temperature=0.2,
            ),
        )
        raw = resp.text or ""
        data = json.loads(raw)
    except Exception:
        return None

    pattern = (data.get("pattern") or "").strip()
    category = (data.get("category") or "").strip()
    reasoning = (data.get("reasoning") or "").strip()
    if not pattern or not category:
        return None
    if category not in available_categories:
        return None

    try:
        compiled = re.compile(pattern, re.IGNORECASE)
    except re.error:
        return None
    if not compiled.search(description):
        return None

    return {"pattern": pattern, "category": category, "reasoning": reasoning}


def count_matches(pattern: str, descriptions: list[str]) -> int:
    """Count how many of the given descriptions the pattern would match."""
    try:
        rx = re.compile(pattern, re.IGNORECASE)
    except re.error:
        return 0
    return sum(1 for d in descriptions if rx.search(d))


def _build_prompt(
    *,
    description: str,
    chosen_category: str,
    available_categories: list[str],
    sample_uncategorized: list[str],
) -> str:
    cats = "\n".join(f"  - {c}" for c in available_categories if not c.startswith("❓"))
    sample_block = ""
    if sample_uncategorized:
        sample = "\n".join(f"  - {s}" for s in sample_uncategorized[:25])
        sample_block = (
            "\n\nOther currently-uncategorized rows (for context — your regex MAY also "
            f"capture some of these if they are the same merchant):\n{sample}"
        )

    return (
        f"Available categories:\n{cats}\n\n"
        f"The user just categorized this row as `{chosen_category}`:\n"
        f"  description: {description!r}\n"
        f"\nPropose a regex `pattern` (case-insensitive, no flags syntax) and the "
        f"`category` (must be one of the list above). The pattern MUST match the "
        f"description above. Keep `reasoning` to one short sentence."
        f"{sample_block}"
    )
