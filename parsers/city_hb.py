"""Synthetic City HB (Honda City Hybrid) installment transactions.

Auto-debit payments that don't appear in CC statements.
Schedule: Rp 5,097,000 on the 22nd of each month, 60 instalments total.
Nov 2025 = 29/60, Jan 2026 = 31/60, ends Jun 2028 = 60/60.
"""
from __future__ import annotations

from datetime import date

_AMOUNT = 5_097_000
_START = date(2025, 11, 22)
_START_N = 29
_TOTAL = 60


def _next_22nd(d: date) -> date:
    if d.month == 12:
        return date(d.year + 1, 1, 22)
    return date(d.year, d.month + 1, 22)


def parse() -> tuple[list[dict], dict]:
    today = date.today()
    rows: list[dict] = []
    current = _START
    n = _START_N
    while n <= _TOTAL and current <= today:
        rows.append({
            "date": current.isoformat(),
            "posting_date": current.isoformat(),
            "description": f"CITY HB {n}/{_TOTAL}",
            "amount_idr": float(_AMOUNT),
            "is_credit": False,
            "source": "city_hb",
            "source_file": "city_hb",
        })
        current = _next_22nd(current)
        n += 1
    audit = {
        "source_file": "city_hb",
        "statement_date": None,
        "row_count": len(rows),
    }
    return rows, audit
