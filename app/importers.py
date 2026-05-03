"""File-level importers: parse → pipeline → stage for DB commit.

Usage:
    staged = stage_file(tmp_path, original_name, source_type)
    # inspect staged.rows_to_insert, staged.audit …
    result = commit_pending()   # apply to DB
"""
from __future__ import annotations

import hashlib
import sys
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from parsers import cimb, bri, marketplace    # noqa: E402
from normalize import normalize, to_dicts       # noqa: E402
from dedup import dedup_cc_marketplace          # noqa: E402
from categorize import load_rules, categorize   # noqa: E402
from app import db                              # noqa: E402

_CC_SOURCES = {"cimb", "bri"}
_MKT_SOURCES = {"shopee", "tokopedia"}


# ---------------------------------------------------------------------------
# Staging state — one pending import at a time (single-user personal app)
# ---------------------------------------------------------------------------

@dataclass
class StagedImport:
    source_type: str
    file_name: str
    file_hash: str
    rows_to_insert: list[dict] = field(default_factory=list)
    db_rows_to_delete: list[str] = field(default_factory=list)
    rows_dropped_count: int = 0
    already_imported: bool = False
    already_imported_on: str = ""   # timestamp of prior run
    audit: dict = field(default_factory=dict)
    error: str | None = None
    proposed_matches: list[dict] = field(default_factory=list)
    # Each entry: {cc_tx_id, cc_description, cc_amount, cc_date,
    #              marketplace_order_id, marketplace_items, marketplace_amount,
    #              amount_delta, day_delta}


_pending: StagedImport | None = None
_lock = RLock()


def get_pending() -> StagedImport | None:
    with _lock:
        return _pending


def clear_pending() -> None:
    global _pending
    with _lock:
        _pending = None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def stage_file(
    tmp_path: Path,
    original_name: str,
    source_type: str,
) -> StagedImport:
    """Parse the file, run the pipeline, and store a staged result."""
    global _pending

    fhash = db.hash_file(tmp_path)

    # Idempotency — already imported?
    if db.is_file_imported(fhash):
        row = db._db().execute(
            "SELECT ts FROM ingestion_runs WHERE file_hash = ? AND status = 'ok' LIMIT 1",
            (fhash,),
        ).fetchone()
        staged = StagedImport(
            source_type=source_type,
            file_name=original_name,
            file_hash=fhash,
            already_imported=True,
            already_imported_on=row["ts"] if row else "",
        )
        with _lock:
            _pending = staged
        return staged

    try:
        staged = _run_pipeline(tmp_path, original_name, source_type, fhash)
    except Exception as exc:
        staged = StagedImport(
            source_type=source_type,
            file_name=original_name,
            file_hash=fhash,
            error=str(exc),
        )

    with _lock:
        _pending = staged
    return staged


def commit_pending() -> StagedImport | None:
    """Apply the pending staged import to the database."""
    global _pending
    with _lock:
        staged = _pending
        if staged is None or staged.error or staged.already_imported:
            return staged

        conn = db._db()

        # Delete the CC rows that marketplace data replaces
        for tx_id in staged.db_rows_to_delete:
            conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
        conn.commit()

        # Upsert new rows
        for row in staged.rows_to_insert:
            db.upsert_transaction(row)

        # Persist confirmed match decisions so re-imports respect them
        for m in staged.proposed_matches:
            db.save_match_decision(
                cc_tx_id=m["cc_tx_id"],
                marketplace_order_id=m["marketplace_order_id"],
                decision="confirmed",
            )

        # Record the ingestion run
        db.record_ingestion(
            source_type=staged.source_type,
            fhash=staged.file_hash,
            file_name=staged.file_name,
            row_count=len(staged.rows_to_insert),
        )

        _pending = None
        return staged


def reject_match(cc_tx_id: str, order_id: str) -> bool:
    """Remove a proposed match from pending: keep the CC row, drop the marketplace items."""
    global _pending
    with _lock:
        if _pending is None:
            return False

        # Remove CC row from the delete list
        if cc_tx_id not in _pending.db_rows_to_delete:
            return False
        _pending.db_rows_to_delete = [
            x for x in _pending.db_rows_to_delete if x != cc_tx_id
        ]

        # Remove marketplace items for this order from rows_to_insert
        _pending.rows_to_insert = [
            r for r in _pending.rows_to_insert
            if r.get("parent_order_id") != order_id
        ]

        # Remove from proposed_matches
        _pending.proposed_matches = [
            m for m in _pending.proposed_matches
            if not (m["cc_tx_id"] == cc_tx_id and m["marketplace_order_id"] == order_id)
        ]

        # Persist the rejection so re-upload respects it
        db.save_match_decision(cc_tx_id, order_id, "rejected")
        return True


# ---------------------------------------------------------------------------
# Pipeline internals
# ---------------------------------------------------------------------------

def _stable_id(row: dict, idx: int) -> str:
    blob = "|".join([
        str(row.get("source_file", "")),
        str(idx),
        str(row.get("date", "")),
        f"{float(row.get('amount_idr', 0)):.2f}",
        str(row.get("description", "")),
    ])
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _run_pipeline(
    tmp_path: Path,
    original_name: str,
    source_type: str,
    fhash: str,
) -> StagedImport:
    # 1. Parse
    raw_rows, parse_audit = _parse(tmp_path, source_type)
    if not raw_rows:
        return StagedImport(
            source_type=source_type,
            file_name=original_name,
            file_hash=fhash,
            error="No rows found. Check the file format matches the selected type.",
            audit=parse_audit,
        )

    new_dicts = to_dicts(raw_rows)
    for r in new_dicts:
        r["source_file"] = original_name

    # 2. Normalize new rows only
    new_dicts, norm_audit = normalize(new_dicts)

    # 3. Dedup against existing DB rows
    db_rows_to_delete: list[str] = []
    rows_dropped_count = 0
    dedup_audit: dict = {}
    proposed_matches: list[dict] = []

    if source_type in _CC_SOURCES:
        # New CC: check if any are already covered by marketplace rows in DB
        context = [r for r in db.get_all_transactions() if r.get("source") in _MKT_SOURCES]
        _tag(new_dicts, "new")
        _tag(context, "existing")

        deduped, dedup_audit = dedup_cc_marketplace(new_dicts + context)

        new_dicts = [r for r in deduped if r.get("_tag") == "new"]
        surviving_existing = {r["id"] for r in deduped if r.get("_tag") == "existing"}
        db_rows_to_delete = [r["id"] for r in context if r["id"] not in surviving_existing]

    elif source_type in _MKT_SOURCES:
        # New marketplace: match against existing CC rows in DB
        context = [r for r in db.get_all_transactions() if r.get("source") in _CC_SOURCES]
        _tag(new_dicts, "new")
        _tag(context, "existing")

        deduped, dedup_audit = dedup_cc_marketplace(new_dicts + context)

        new_dicts = [r for r in deduped if r.get("_tag") == "new"]
        rows_dropped_count = dedup_audit.get("marketplace_rows_unmatched_dropped", 0)
        surviving_existing = {r["id"] for r in deduped if r.get("_tag") == "existing"}
        db_rows_to_delete = [r["id"] for r in context if r["id"] not in surviving_existing]

        # Build proposed_matches from dedup audit pairs
        cc_by_id = {r["id"]: r for r in context}
        for pair in dedup_audit.get("matched_pairs", []):
            cc_id = pair["cc_tx_id"]
            order_id = pair["group_key"]
            cc_row = cc_by_id.get(cc_id)
            items = [r for r in new_dicts if r.get("parent_order_id") == order_id]
            if cc_row and cc_id in db_rows_to_delete:
                proposed_matches.append({
                    "cc_tx_id": cc_id,
                    "cc_description": cc_row.get("description", ""),
                    "cc_amount": float(cc_row.get("amount_idr", 0)),
                    "cc_date": str(cc_row.get("date", ""))[:10],
                    "marketplace_order_id": order_id,
                    "marketplace_items": items,
                    "marketplace_amount": sum(float(r.get("amount_idr", 0)) for r in items),
                    "amount_delta": pair["amount_delta"],
                    "day_delta": pair["day_delta"],
                })

        # Honour previously rejected decisions
        rejected = db.get_rejected_cc_ids()
        for cc_id in list(rejected):
            if cc_id in db_rows_to_delete:
                prior_order_id = next(
                    (m["marketplace_order_id"] for m in proposed_matches if m["cc_tx_id"] == cc_id),
                    None,
                )
                db_rows_to_delete.remove(cc_id)
                proposed_matches[:] = [m for m in proposed_matches if m["cc_tx_id"] != cc_id]
                if prior_order_id:
                    new_dicts = [r for r in new_dicts if r.get("parent_order_id") != prior_order_id]

    _untag(new_dicts)

    # 4. Categorize
    rules = load_rules(str(ROOT / "categories.yaml"))
    new_dicts = categorize(new_dicts, rules)

    # 5. Assign IDs and stamps
    for i, r in enumerate(new_dicts):
        r["id"] = _stable_id(r, i)
        r.setdefault("category_source", "rule")
        r["file_hash"] = fhash

    audit = {
        **parse_audit,
        "rows_normalized": norm_audit.get("rows_out", len(new_dicts)),
        "cr_pairs_dropped": norm_audit.get("cr_pairs_dropped", 0),
        "rows_to_insert": len(new_dicts),
        "db_rows_to_replace": len(db_rows_to_delete),
        "rows_dropped": rows_dropped_count,
        **{f"dedup_{k}": v for k, v in dedup_audit.items() if isinstance(v, (int, float))},
    }

    return StagedImport(
        source_type=source_type,
        file_name=original_name,
        file_hash=fhash,
        rows_to_insert=new_dicts,
        db_rows_to_delete=db_rows_to_delete,
        rows_dropped_count=rows_dropped_count,
        audit=audit,
        proposed_matches=proposed_matches,
    )


def _parse(path: Path, source_type: str) -> tuple[list, dict]:
    if source_type == "cimb":
        return cimb.parse(path)
    if source_type == "bri":
        return bri.parse(path)
    if source_type == "shopee":
        return marketplace.parse_shopee(path)
    if source_type == "tokopedia":
        return marketplace.parse_tokopedia(path)
    raise ValueError(f"Unknown source_type: {source_type!r}")


def _tag(rows: list[dict], tag: str) -> None:
    for r in rows:
        r["_tag"] = tag


def _untag(rows: list[dict]) -> None:
    for r in rows:
        r.pop("_tag", None)
