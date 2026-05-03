"""Normalize raw parser output: net out CR-paired duplicates, expose
positive/negative amount convention.

Convention after normalize:
- amount_idr > 0  ⇒ spend (debit)
- amount_idr < 0  ⇒ refund / credit (kept as a standalone CR row that did
                     not match any debit; downstream nets it against the
                     month total)

CR-pair netting: a CR row paired with an identical-amount debit on the
same description within ±3 posting-date days is dropped from both sides
(merchant reversal / duplicate post). PAYMENT-THANK YOU is always CR and
has no debit pair, so it survives as a negative; the report filters it
out by category=`_payment`.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Iterable

PAIR_WINDOW_DAYS = 3


def _key(t: dict) -> tuple[str, float]:
    return (t["description"], round(t["amount_idr"], 2))


def to_dicts(transactions: Iterable) -> list[dict]:
    """Accept either Transaction dataclasses or dicts."""
    out = []
    for t in transactions:
        if hasattr(t, "to_dict"):
            out.append(t.to_dict())
        else:
            out.append(dict(t))
    return out


def net_cr_pairs(transactions: list[dict]) -> tuple[list[dict], int]:
    """Drop matching debit+CR pairs. Returns (kept_rows, dropped_pair_count)."""
    from datetime import date

    debits: dict[tuple, list[int]] = {}
    for i, t in enumerate(transactions):
        if not t["is_credit"]:
            debits.setdefault(_key(t), []).append(i)

    drop: set[int] = set()
    for i, t in enumerate(transactions):
        if not t["is_credit"]:
            continue
        candidates = debits.get(_key(t), [])
        cr_post = date.fromisoformat(t["posting_date"])
        for j in candidates:
            if j in drop:
                continue
            db_post = date.fromisoformat(transactions[j]["posting_date"])
            if abs((cr_post - db_post).days) <= PAIR_WINDOW_DAYS:
                drop.add(j)
                drop.add(i)
                break

    kept = [t for i, t in enumerate(transactions) if i not in drop]
    pairs = len(drop) // 2
    return kept, pairs


def signed_amounts(transactions: list[dict]) -> list[dict]:
    """Flip CR rows to negative amounts; debits stay positive."""
    for t in transactions:
        if t["is_credit"]:
            t["amount_idr"] = -abs(t["amount_idr"])
        else:
            t["amount_idr"] = abs(t["amount_idr"])
    return transactions


def normalize(transactions: list[dict]) -> tuple[list[dict], dict]:
    """Run the full normalize pipeline. Returns (rows, audit)."""
    rows = to_dicts(transactions)
    initial = len(rows)
    rows, pairs = net_cr_pairs(rows)
    rows = signed_amounts(rows)
    audit = {
        "rows_in": initial,
        "rows_out": len(rows),
        "cr_pairs_dropped": pairs,
    }
    return rows, audit
