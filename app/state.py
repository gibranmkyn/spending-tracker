"""App state backed by SQLite via app.db.

On first startup (empty DB), runs the full parse → normalize → dedup → categorize
pipeline and seeds the DB. Also migrates any existing manual_transactions.json rows.
Subsequent startups read directly from the DB — fast, and edits survive restarts.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from threading import RLock
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from parsers import cimb, bri, marketplace, city_hb  # noqa: E402
from normalize import normalize, to_dicts             # noqa: E402
from dedup import dedup_cc_marketplace                # noqa: E402
from categorize import load_rules, categorize         # noqa: E402
import manual as manual_store                         # noqa: E402
from app import db                                    # noqa: E402


def _stable_id(row: dict[str, Any], idx: int) -> str:
    blob = "|".join([
        str(row.get("source_file", "")),
        str(idx),
        str(row.get("date", "")),
        f"{float(row.get('amount_idr', 0)):.2f}",
        str(row.get("description", "")),
    ])
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


class State:
    """Thin facade over app.db. Thread-safe via a re-entrant lock."""

    def __init__(self) -> None:
        self._lock = RLock()

    # ------------------------------------------------------------------
    # Properties — always read from DB so they reflect latest state
    # ------------------------------------------------------------------

    @property
    def transactions(self) -> list[dict[str, Any]]:
        return db.get_all_transactions()

    @property
    def categories(self) -> list[str]:
        return db.get_categories()

    @property
    def audits(self) -> list[dict]:
        return []

    # ------------------------------------------------------------------
    # Loading — seeds DB on first run, fast-loads thereafter
    # ------------------------------------------------------------------

    def load(self, data_dir: Path) -> None:
        db.init_db()

        if db.has_any_transactions():
            count = len(db.get_all_transactions())
            print(f"Loaded {count} transactions from DB (fast path)")
            return

        if os.getenv("SAMPLE_DATA"):
            print("DB is empty — seeding from synthetic sample data (SAMPLE_DATA=1) …")
            self._seed_sample(ROOT / "data" / "sample" / "transactions.json")
            return

        print("DB is empty — seeding from raw files …")
        self._seed(data_dir)

    def _seed_sample(self, sample_path: Path) -> None:
        """Seed the DB from the synthetic sample dataset. No PDFs required."""
        if not sample_path.exists():
            print(f"  ⚠ sample file not found: {sample_path}", file=sys.stderr)
            return

        rows = json.loads(sample_path.read_text())
        rules = load_rules(str(ROOT / "categories.yaml"))
        rows = categorize(rows, rules)

        for i, r in enumerate(rows):
            r["id"] = _stable_id(r, i)
            r["category_source"] = "rule"
            db.upsert_transaction(r)
        print(f"Seeded {len(rows)} sample transactions into DB")

    def _seed(self, data_dir: Path) -> None:
        """Run the full pipeline and populate the DB. Called once on first startup."""
        all_rows: list = []
        audits: list[dict] = []

        cimb_dir = data_dir / "statements" / "cimb"
        bri_dir = data_dir / "statements" / "bri"

        for f in sorted(cimb_dir.glob("CC_Statement_*.pdf")):
            fhash = db.hash_file(f)
            rows, a = cimb.parse(f)
            all_rows.extend(rows)
            audits.append(a)
            print(f"  cimb  {f.name}  {a['row_count']} rows")
            db.record_ingestion(
                source_type="cimb", fhash=fhash,
                file_name=f.name, row_count=a["row_count"],
            )

        for f in sorted(bri_dir.glob("*_Billing_Statement_*.pdf")):
            fhash = db.hash_file(f)
            try:
                rows, a = bri.parse(f)
            except Exception as e:
                print(f"  bri   {f.name} FAILED: {e}", file=sys.stderr)
                db.record_ingestion(
                    source_type="bri", fhash=fhash,
                    file_name=f.name, row_count=0,
                    status="error", error=str(e),
                )
                continue
            all_rows.extend(rows)
            audits.append(a)
            print(f"  bri   {f.name}  {a['row_count']} rows")
            db.record_ingestion(
                source_type="bri", fhash=fhash,
                file_name=f.name, row_count=a["row_count"],
            )

        marketplace_dir = data_dir / "marketplace"
        for spec, parser, src_type in [
            ("shopee_orders.json",    marketplace.parse_shopee,    "shopee"),
            ("tokopedia_orders.json", marketplace.parse_tokopedia, "tokopedia"),
        ]:
            for path in sorted(marketplace_dir.glob(spec)):
                fhash = db.hash_file(path)
                rows_m, a_m = parser(path)
                all_rows.extend(rows_m)
                audits.append(a_m)
                print(f"  {src_type}  {path.name}  {a_m['row_count']} rows")
                db.record_ingestion(
                    source_type=src_type, fhash=fhash,
                    file_name=path.name, row_count=a_m["row_count"],
                )

        city_hb_rows, city_hb_audit = city_hb.parse()
        all_rows.extend(city_hb_rows)
        audits.append(city_hb_audit)
        print(f"  city_hb  {city_hb_audit['row_count']} synthetic rows")
        db.record_ingestion(
            source_type="city_hb", fhash="city_hb_synthetic",
            file_name="city_hb_synthetic", row_count=city_hb_audit["row_count"],
        )

        rows = to_dicts(all_rows)
        rows, norm_audit = normalize(rows)
        rows, _ = dedup_cc_marketplace(rows)
        rules = load_rules(str(ROOT / "categories.yaml"))
        rows = categorize(rows, rules)

        for i, r in enumerate(rows):
            r["id"] = _stable_id(r, i)
            r["category_source"] = "rule"
            db.upsert_transaction(r)

        # Migrate existing manual_transactions.json into the DB
        manual_rows = manual_store.load_manual()
        for mr in manual_rows:
            db.insert_manual(
                tx_id=mr["id"],
                date=str(mr["date"])[:10],
                description=mr["description"],
                amount_idr=float(mr["amount_idr"]),
                category=mr["category"],
                created_at=mr.get("created_at", db._now()),
            )

        total = len(rows) + len(manual_rows)
        print(f"Seeded {total} transactions into DB ({len(manual_rows)} manual)")

    # ------------------------------------------------------------------
    # Read / write API used by the FastAPI routes
    # ------------------------------------------------------------------

    def get(self, tx_id: str) -> dict[str, Any] | None:
        return db.get_transaction(tx_id)

    def set_category(self, tx_id: str, category: str) -> dict[str, Any] | None:
        """Update category in DB and return the updated row, or None on failure."""
        if category not in self.categories:
            return None
        ok = db.set_category(tx_id, category)
        return db.get_transaction(tx_id) if ok else None

    # ------------------------------------------------------------------
    # Manual-row CRUD
    # ------------------------------------------------------------------

    def add_manual(
        self,
        *,
        date: str,
        description: str,
        amount_idr: float,
        category: str,
    ) -> dict[str, Any]:
        if category not in self.categories:
            raise ValueError("unknown category")

        import uuid
        from datetime import datetime

        tx_id = uuid.uuid4().hex[:16]
        created_at = datetime.utcnow().isoformat(timespec="seconds")

        db.insert_manual(
            tx_id=tx_id,
            date=date,
            description=description.strip(),
            amount_idr=float(amount_idr),
            category=category,
            created_at=created_at,
        )
        row = db.get_transaction(tx_id)
        if row is None:
            raise RuntimeError("Failed to retrieve newly inserted manual transaction")
        return row

    def remove_manual(self, tx_id: str) -> bool:
        return db.delete_transaction(tx_id)


# Module-level singleton.
state = State()
