"""Persistence for user-entered transactions.

Manual rows are saved to `data/manual_transactions.json` so they survive
server restarts. Loaded by both `app/state.py` (webapp) and `analyze.py`
(static script). Each row already carries a user-chosen category, so the
rule engine should NOT re-categorize them; they bypass `categorize()`.

The JSON file is created lazily on first append.
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, date as _date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
MANUAL_PATH = ROOT / "data" / "manual_transactions.json"

_lock = threading.RLock()


def _read() -> list[dict[str, Any]]:
    if not MANUAL_PATH.exists():
        return []
    try:
        data = json.loads(MANUAL_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def _write(rows: list[dict[str, Any]]) -> None:
    MANUAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANUAL_PATH.write_text(
        json.dumps(rows, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_manual() -> list[dict[str, Any]]:
    """Return manual rows in transaction-dict shape, ready to merge into the pipeline."""
    with _lock:
        return [_normalize(r) for r in _read()]


def append_manual(
    *,
    date: str,
    description: str,
    amount_idr: float,
    category: str,
) -> dict[str, Any]:
    """Validate, persist, and return the new row dict."""
    if not description.strip():
        raise ValueError("description is required")
    if amount_idr <= 0:
        raise ValueError("amount must be positive")
    try:
        _date.fromisoformat(date)
    except (TypeError, ValueError) as exc:
        raise ValueError("date must be ISO YYYY-MM-DD") from exc

    row = _normalize({
        "id": uuid.uuid4().hex[:16],
        "date": date,
        "description": description.strip(),
        "amount_idr": float(amount_idr),
        "category": category,
        "created_at": datetime.utcnow().isoformat(timespec="seconds"),
    })

    with _lock:
        rows = _read()
        rows.append(_for_disk(row))
        _write(rows)
    return row


def delete_manual(tx_id: str) -> bool:
    """Remove a manual row by id. Returns True if found and removed."""
    with _lock:
        rows = _read()
        kept = [r for r in rows if r.get("id") != tx_id]
        if len(kept) == len(rows):
            return False
        _write(kept)
        return True


def _normalize(r: dict[str, Any]) -> dict[str, Any]:
    """Stamp the fixed fields every transaction-dict needs downstream."""
    return {
        "id": r["id"],
        "date": r["date"],
        "description": r["description"],
        "amount_idr": float(r["amount_idr"]),
        "is_credit": False,
        "source": "manual",
        "source_file": "manual_transactions.json",
        "category": r["category"],
        "category_source": "manual",
        "created_at": r.get("created_at", ""),
    }


def _for_disk(r: dict[str, Any]) -> dict[str, Any]:
    """Persist only the user-authored fields; the rest are derived on load."""
    return {
        "id": r["id"],
        "date": r["date"],
        "description": r["description"],
        "amount_idr": r["amount_idr"],
        "category": r["category"],
        "created_at": r["created_at"],
    }
