"""Dedup marketplace rows against CC rows.

CC statements are the source of truth. Marketplace data enriches matched CC
lines with item-level detail.

Shopee orders: after Phase C line-item expansion, one order becomes N rows each
with the same parent_order_id. Dedup groups them by parent_order_id, sums
their amounts, and matches that sum against a CC charge. If matched: drop the
CC row, keep all N item rows. If unmatched: drop all N item rows.

Tokopedia orders: no item expansion (no items field), so each row is matched
individually as before.

Match criteria (per order group):
  - abs(cc.amount_idr - group_total) <= max(2000, group_total * 0.005)
  - abs((cc.posting_date - mkt.date).days) <= 14
  - cc.description contains a marketplace keyword (SHOPEE / TOKOPEDIA / TKP / MIDTRANS-)

Each CC row matches at most one marketplace order (greedy by marketplace date desc).
Unmatched marketplace rows/groups are dropped (paid via e-wallet/transfer/COD).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

_CC_SOURCES = {"cimb", "bri"}
_MKT_SOURCES = {"shopee", "tokopedia"}

_SHOPEE_KW = ("SHOPEE",)
_TOKO_KW = ("TOKOPEDIA", "TKP", "MIDTRANS-")

AMOUNT_PCT = 0.005
AMOUNT_ABS = 2000.0
DATE_DAYS = 14


def _mkt_keywords(source: str) -> tuple[str, ...]:
    return _SHOPEE_KW if source == "shopee" else _TOKO_KW


def _matches_keyword(cc_desc: str, kws: tuple[str, ...]) -> bool:
    upper = cc_desc.upper()
    return any(kw in upper for kw in kws)


def _parse_date(val: str | date) -> date:
    if isinstance(val, date):
        return val
    return date.fromisoformat(val)


def dedup_cc_marketplace(rows: list[dict]) -> tuple[list[dict], dict]:
    """Drop CC rows that duplicate a marketplace order.

    Returns (deduped_rows, audit).
    """
    cc_indices: list[int] = []
    mkt_indices: list[int] = []

    for i, r in enumerate(rows):
        src = r.get("source", "")
        if src in _CC_SOURCES:
            cc_indices.append(i)
        elif src in _MKT_SOURCES:
            mkt_indices.append(i)

    # Group marketplace rows by parent_order_id.
    # Rows without parent_order_id are each their own group (keyed by index).
    groups: dict[str, list[int]] = defaultdict(list)
    for i in mkt_indices:
        pid = rows[i].get("parent_order_id")
        key = pid if pid else f"__solo_{i}__"
        groups[key].append(i)

    # Build one "match unit" per group: representative date, source, total amount.
    group_keys = list(groups.keys())
    # Sort groups by their earliest date, descending (greedy latest-first).
    def _group_date(key: str) -> date:
        return min(_parse_date(rows[i]["date"]) for i in groups[key])

    group_keys_sorted = sorted(group_keys, key=_group_date, reverse=True)

    drop_cc: set[int] = set()
    matched_groups: set[str] = set()
    matched_pairs_info: list[tuple[str, str, float, int]] = []  # (cc_id, group_key, a_diff, d_diff)

    for gk in group_keys_sorted:
        g_indices = groups[gk]
        g_total = sum(float(rows[i]["amount_idr"]) for i in g_indices)
        g_date = min(_parse_date(rows[i]["date"]) for i in g_indices)
        g_source = rows[g_indices[0]].get("source", "shopee")
        kws = _mkt_keywords(g_source)
        amount_tol = max(AMOUNT_ABS, g_total * AMOUNT_PCT)

        best = None
        best_score = float("inf")
        best_a_diff = 0.0
        best_d_diff = 0
        for ci in cc_indices:
            if ci in drop_cc:
                continue
            cr = rows[ci]
            cc_amount = float(cr["amount_idr"])
            a_diff = abs(cc_amount - g_total)
            if a_diff > amount_tol:
                continue
            cc_post = _parse_date(cr["posting_date"])
            d_diff = abs((cc_post - g_date).days)
            if d_diff > DATE_DAYS:
                continue
            if not _matches_keyword(cr["description"], kws):
                continue
            score = d_diff + (a_diff / 100)
            if score < best_score:
                best_score = score
                best = ci
                best_a_diff = a_diff
                best_d_diff = d_diff

        if best is not None:
            drop_cc.add(best)
            matched_groups.add(gk)
            matched_pairs_info.append((
                rows[best].get("id", ""),
                gk,
                best_a_diff,
                best_d_diff,
            ))

    unmatched_groups = [gk for gk in group_keys if gk not in matched_groups]
    unmatched_mkt_indices = [i for gk in unmatched_groups for i in groups[gk]]
    sample_unmatched = [rows[i]["description"] for i in unmatched_mkt_indices[:5]]

    drop_set = drop_cc | set(unmatched_mkt_indices)
    deduped = [r for i, r in enumerate(rows) if i not in drop_set]

    audit = {
        "cc_rows_dropped": len(drop_cc),
        "marketplace_rows_kept": sum(len(groups[gk]) for gk in matched_groups),
        "marketplace_orders_matched": len(matched_groups),
        "marketplace_rows_unmatched_dropped": len(unmatched_mkt_indices),
        "sample_unmatched_dropped": sample_unmatched,
        "matched_pairs": [
            {"cc_tx_id": cc_id, "group_key": gk, "amount_delta": a_diff, "day_delta": d_diff}
            for cc_id, gk, a_diff, d_diff in matched_pairs_info
        ],
    }
    return deduped, audit
