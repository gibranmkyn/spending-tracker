"""Parse Shopee and Tokopedia order exports (JSON) into Transaction objects."""
from __future__ import annotations

import json
from collections import Counter
from datetime import date
from pathlib import Path

from parsers.cimb import Transaction


def parse_shopee(
    json_path: str | Path,
) -> tuple[list[Transaction], dict]:
    """Parse shopee_orders.json → one Transaction per line item.

    Amounts are allocated proportionally from order.total by item list price,
    so sum(item.amount_idr) == order.total exactly. The order_id is stored in
    parent_order_id so dedup.py can group items back into a single order total
    when matching against CC charges.

    Orders with no items fall back to one order-level row (legacy behaviour).
    Cancelled orders and orders with no ship_date are skipped.
    """
    json_path = Path(json_path)
    data = json.loads(json_path.read_text(encoding="utf-8"))
    orders = data.get("orders", [])

    rows: list[Transaction] = []
    skipped = Counter()
    order_count = 0

    for order in orders:
        status = (order.get("status") or "").lower()
        if "cancelled" in status:
            skipped["cancelled"] += 1
            continue

        ship_date_str = order.get("ship_date")
        if not ship_date_str:
            skipped["no_ship_date"] += 1
            continue

        try:
            tx_date = date.fromisoformat(ship_date_str)
        except ValueError:
            skipped["bad_date"] += 1
            continue

        order_count += 1
        shop = order.get("shop", "")
        order_id = str(order.get("order_id", ""))
        total = float(order.get("total", 0) or 0)
        items = order.get("items", [])
        raw_str = json.dumps(order, ensure_ascii=False)

        if not items:
            # Fallback: emit one order-level row (no item expansion)
            rows.append(
                Transaction(
                    date=tx_date,
                    posting_date=tx_date,
                    description=f"SHOPEE {shop}",
                    amount_idr=total,
                    is_credit=False,
                    source="shopee",
                    source_file=json_path.name,
                    raw=raw_str,
                    parent_order_id=order_id or None,
                )
            )
            continue

        # Compute proportional allocation from order total.
        # item.price is list price (pre-discount); total is what was charged.
        list_prices = [float(i.get("price", 0)) * int(i.get("qty", 1)) for i in items]
        list_sum = sum(list_prices)

        for i, item in enumerate(items):
            item_name = item.get("name", "")[:120]
            if list_sum > 0:
                item_amount = round((list_prices[i] / list_sum) * total, 2)
            else:
                item_amount = round(total / len(items), 2)

            desc = f"SHOPEE {shop} — {item_name}"
            rows.append(
                Transaction(
                    date=tx_date,
                    posting_date=tx_date,
                    description=desc,
                    amount_idr=item_amount,
                    is_credit=False,
                    source="shopee",
                    source_file=json_path.name,
                    raw=raw_str,
                    parent_order_id=order_id or None,
                )
            )

        # Fix rounding: last item absorbs any cent-level residual
        if rows and order_id:
            order_rows = [r for r in rows if r.parent_order_id == order_id]
            if order_rows:
                allocated = sum(r.amount_idr for r in order_rows)
                residual = round(total - allocated, 2)
                if residual != 0:
                    order_rows[-1].amount_idr = round(order_rows[-1].amount_idr + residual, 2)

    parsed_total = sum(r.amount_idr for r in rows)
    audit = {
        "source_file": json_path.name,
        "row_count": len(rows),
        "order_count": order_count,
        "parsed_total": round(parsed_total, 2),
        "skipped_count": sum(skipped.values()),
        "skipped_reasons": dict(skipped),
    }
    return rows, audit


def parse_tokopedia(
    json_path: str | Path,
) -> tuple[list[Transaction], dict]:
    """Parse output/tokopedia_orders.json → (transactions, audit).

    EXCLUSIONS:
    - vertical == 'cobrand': credit-card bill payments (already in BRI statements).
    - status containing 'Dibatalkan': cancelled orders.
    """
    json_path = Path(json_path)
    data = json.loads(json_path.read_text(encoding="utf-8"))
    orders = data.get("orders", [])

    rows: list[Transaction] = []
    skipped = Counter()

    for order in orders:
        vertical = order.get("vertical", "")
        if vertical == "cobrand":
            skipped["cobrand"] += 1
            continue

        status = order.get("status", "")
        if "Dibatalkan" in status:
            skipped["cancelled"] += 1
            continue

        create_date_str = order.get("create_date")
        if not create_date_str:
            skipped["no_date"] += 1
            continue

        try:
            tx_date = date.fromisoformat(create_date_str)
        except ValueError:
            skipped["bad_date"] += 1
            continue

        title = order.get("title", "")
        if vertical == "listrik_pln":
            description = f"PLN ELECTRICITY — {title}"
        else:
            # marketplace_tts, marketplace, or anything else
            description = f"TOKOPEDIA {title[:80]}"

        total = order.get("total", 0) or 0

        rows.append(
            Transaction(
                date=tx_date,
                posting_date=tx_date,
                description=description,
                amount_idr=float(total),
                is_credit=False,
                source="tokopedia",
                source_file=json_path.name,
                raw=json.dumps(order, ensure_ascii=False),
            )
        )

    parsed_total = sum(r.amount_idr for r in rows)
    audit = {
        "source_file": json_path.name,
        "row_count": len(rows),
        "parsed_total": round(parsed_total, 2),
        "skipped_count": sum(skipped.values()),
        "skipped_reasons": dict(skipped),
    }
    return rows, audit
