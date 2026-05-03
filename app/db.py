"""SQLite persistence layer for Family Financials.

Thread-local connections, WAL mode. Schema versioned via __migrations__.
DB lives at data/familyfinancials.db (relative to project root).
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "familyfinancials.db"

_tl = threading.local()


def _db() -> sqlite3.Connection:
    if not hasattr(_tl, "conn"):
        _tl.conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        _tl.conn.row_factory = sqlite3.Row
        _tl.conn.execute("PRAGMA journal_mode=WAL")
        _tl.conn.execute("PRAGMA synchronous=NORMAL")
        _tl.conn.execute("PRAGMA foreign_keys=ON")
    return _tl.conn


def _now() -> str:
    return datetime.utcnow().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Init / migrations
# ---------------------------------------------------------------------------

_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS __migrations__ (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id               TEXT PRIMARY KEY,
    source           TEXT NOT NULL DEFAULT '',
    source_file      TEXT NOT NULL DEFAULT '',
    file_hash        TEXT NOT NULL DEFAULT '',
    date             TEXT NOT NULL,
    ym               TEXT NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    amount_idr       REAL NOT NULL,
    category         TEXT NOT NULL DEFAULT '❓ uncategorized',
    category_source  TEXT NOT NULL DEFAULT 'rule',
    parent_order_id  TEXT,
    raw_json         TEXT,
    created_at       TEXT NOT NULL DEFAULT '',
    updated_at       TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_tx_ym       ON transactions(ym);
CREATE INDEX IF NOT EXISTS idx_tx_category ON transactions(category);
CREATE INDEX IF NOT EXISTS idx_tx_fhash    ON transactions(file_hash);

CREATE TABLE IF NOT EXISTS ingestion_runs (
    id          TEXT PRIMARY KEY,
    ts          TEXT NOT NULL,
    source_type TEXT NOT NULL,
    file_hash   TEXT NOT NULL,
    file_name   TEXT NOT NULL,
    row_count   INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'ok',
    error       TEXT
);

CREATE TABLE IF NOT EXISTS match_decisions (
    id                  TEXT PRIMARY KEY,
    cc_tx_id            TEXT NOT NULL,
    marketplace_tx_id   TEXT NOT NULL,
    decision            TEXT NOT NULL,
    decided_at          TEXT NOT NULL
);
"""

_SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS rule_suggestions (
    id            TEXT PRIMARY KEY,
    tx_id         TEXT NOT NULL,
    pattern       TEXT NOT NULL,
    category      TEXT NOT NULL,
    reasoning     TEXT NOT NULL DEFAULT '',
    match_count   INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'pending',
    suggested_at  TEXT NOT NULL,
    decided_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_sugg_status ON rule_suggestions(status);
"""

# v3: owner concept removed. Drop the column + index if they exist.
# We handle this in Python rather than raw SQL because ALTER TABLE DROP COLUMN
# on a non-existent column raises an error (SQLite ≥3.35 supports IF EXISTS
# for DROP COLUMN only in newer versions, and fresh DBs won't have the column).
_SCHEMA_V3 = None  # handled in init_db


_MIGRATIONS: list[tuple[int, str]] = [
    (1, _SCHEMA_V1),
    (2, _SCHEMA_V2),
]


def init_db(db_path: Path | None = None) -> None:
    global DB_PATH
    if db_path is not None:
        DB_PATH = db_path
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    conn = _db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS __migrations__ (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL
        )
    """)
    conn.commit()

    applied = {row[0] for row in conn.execute("SELECT version FROM __migrations__")}
    for version, sql in _MIGRATIONS:
        if version not in applied:
            conn.executescript(sql)
            conn.execute(
                "INSERT OR IGNORE INTO __migrations__(version, applied_at) VALUES (?, ?)",
                (version, _now()),
            )
            conn.commit()

    # v3: drop owner column if it exists (fresh DBs never had it, so skip gracefully).
    if 3 not in applied:
        cols = [row[1] for row in conn.execute("PRAGMA table_info(transactions)")]
        if "owner" in cols:
            conn.executescript("DROP INDEX IF EXISTS idx_tx_owner; ALTER TABLE transactions DROP COLUMN owner;")
        conn.execute(
            "INSERT OR IGNORE INTO __migrations__(version, applied_at) VALUES (?, ?)",
            (3, _now()),
        )
        conn.commit()


# ---------------------------------------------------------------------------
# File-hash helpers (for idempotent ingestion)
# ---------------------------------------------------------------------------

def hash_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def is_file_imported(fhash: str) -> bool:
    row = _db().execute(
        "SELECT 1 FROM ingestion_runs WHERE file_hash = ? AND status = 'ok' LIMIT 1",
        (fhash,),
    ).fetchone()
    return row is not None


def record_ingestion(
    *,
    source_type: str,
    fhash: str,
    file_name: str,
    row_count: int,
    status: str = "ok",
    error: str | None = None,
) -> str:
    run_id = uuid.uuid4().hex[:16]
    conn = _db()
    conn.execute(
        """INSERT INTO ingestion_runs(id, ts, source_type, file_hash, file_name, row_count, status, error)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (run_id, _now(), source_type, fhash, file_name, row_count, status, error),
    )
    conn.commit()
    return run_id


# ---------------------------------------------------------------------------
# Transaction CRUD
# ---------------------------------------------------------------------------

def upsert_transaction(row: dict[str, Any]) -> None:
    """Insert or update a transaction row.

    Manual category overrides are never overwritten on re-import.
    """
    conn = _db()
    existing = conn.execute(
        "SELECT category_source FROM transactions WHERE id = ?", (row["id"],)
    ).fetchone()

    now = _now()
    date_str = str(row.get("date", ""))[:10]
    ym = date_str[:7] if len(date_str) >= 7 else ""
    raw = json.dumps(row, ensure_ascii=False, default=str)

    if existing is None:
        conn.execute(
            """INSERT INTO transactions
               (id, source, source_file, file_hash, date, ym, description,
                amount_idr, category, category_source, parent_order_id, raw_json,
                created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                row["id"],
                row.get("source", ""),
                row.get("source_file", ""),
                row.get("file_hash", ""),
                date_str,
                ym,
                row.get("description", ""),
                float(row.get("amount_idr", 0)),
                row.get("category", "❓ uncategorized"),
                row.get("category_source", "rule"),
                row.get("parent_order_id"),
                raw,
                row.get("created_at", now),
                now,
            ),
        )
        conn.commit()
    elif existing["category_source"] != "manual":
        conn.execute(
            """UPDATE transactions SET
               source=?, source_file=?, file_hash=?, date=?, ym=?,
               description=?, amount_idr=?, category=?, category_source=?,
               parent_order_id=?, raw_json=?, updated_at=?
               WHERE id=?""",
            (
                row.get("source", ""),
                row.get("source_file", ""),
                row.get("file_hash", ""),
                date_str,
                ym,
                row.get("description", ""),
                float(row.get("amount_idr", 0)),
                row.get("category", "❓ uncategorized"),
                row.get("category_source", "rule"),
                row.get("parent_order_id"),
                raw,
                now,
                row["id"],
            ),
        )
        conn.commit()
    # else: row has manual override — leave it untouched


def set_category(tx_id: str, category: str) -> bool:
    conn = _db()
    r = conn.execute(
        "UPDATE transactions SET category=?, category_source='manual', updated_at=? WHERE id=?",
        (category, _now(), tx_id),
    )
    conn.commit()
    return r.rowcount > 0


def get_transaction(tx_id: str) -> dict[str, Any] | None:
    row = _db().execute("SELECT * FROM transactions WHERE id=?", (tx_id,)).fetchone()
    return _to_dict(row) if row else None


def get_all_transactions() -> list[dict[str, Any]]:
    rows = _db().execute(
        "SELECT * FROM transactions ORDER BY date ASC, id ASC"
    ).fetchall()
    return [_to_dict(r) for r in rows]


def get_categories() -> list[str]:
    rows = _db().execute(
        "SELECT DISTINCT category FROM transactions ORDER BY category"
    ).fetchall()
    return [r[0] for r in rows]


def has_any_transactions() -> bool:
    row = _db().execute("SELECT 1 FROM transactions LIMIT 1").fetchone()
    return row is not None


def insert_manual(
    *,
    tx_id: str,
    date: str,
    description: str,
    amount_idr: float,
    category: str,
    created_at: str,
) -> None:
    now = _now()
    ym = date[:7]
    raw = json.dumps(
        {
            "id": tx_id,
            "date": date,
            "description": description,
            "amount_idr": amount_idr,
            "category": category,
            "category_source": "manual",
            "source": "manual",
            "source_file": "manual",
            "is_credit": False,
            "created_at": created_at,
        },
        ensure_ascii=False,
    )
    conn = _db()
    conn.execute(
        """INSERT INTO transactions
           (id, source, source_file, file_hash, date, ym, description,
            amount_idr, category, category_source, parent_order_id, raw_json,
            created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            tx_id,
            "manual",
            "manual",
            "",
            date,
            ym,
            description,
            float(amount_idr),
            category,
            "manual",
            None,
            raw,
            created_at,
            now,
        ),
    )
    conn.commit()


def delete_transaction(tx_id: str) -> bool:
    conn = _db()
    r = conn.execute(
        "DELETE FROM transactions WHERE id=? AND source='manual'", (tx_id,)
    )
    conn.commit()
    return r.rowcount > 0


def save_match_decision(cc_tx_id: str, marketplace_order_id: str, decision: str) -> None:
    """Persist a match decision (confirmed / rejected / standalone)."""
    conn = _db()
    rid = uuid.uuid4().hex[:16]
    conn.execute(
        """INSERT OR REPLACE INTO match_decisions(id, cc_tx_id, marketplace_tx_id, decision, decided_at)
           VALUES (?, ?, ?, ?, ?)""",
        (rid, cc_tx_id, marketplace_order_id, decision, _now()),
    )
    conn.commit()


def get_rejected_cc_ids() -> set[str]:
    """Return cc_tx_ids the user has previously rejected as false matches."""
    rows = _db().execute(
        "SELECT cc_tx_id FROM match_decisions WHERE decision = 'rejected'"
    ).fetchall()
    return {r[0] for r in rows}


def get_standalone_cc_ids() -> set[str]:
    """Return CC tx ids the user has marked as standalone (no marketplace order)."""
    rows = _db().execute(
        "SELECT cc_tx_id FROM match_decisions WHERE decision = 'standalone'"
    ).fetchall()
    return {r[0] for r in rows}


def get_unmatched_marketplace_cc_rows() -> list[dict]:
    """CC rows with a marketplace keyword that have never been replaced or dismissed."""
    standalone = get_standalone_cc_ids()
    rows = _db().execute(
        """SELECT * FROM transactions
           WHERE source IN ('cimb', 'bri')
           AND (
               UPPER(description) LIKE '%SHOPEE%'
               OR UPPER(description) LIKE '%TOKOPEDIA%'
               OR UPPER(description) LIKE '%MIDTRANS%'
               OR UPPER(description) LIKE '% TKP%'
           )
           ORDER BY date DESC"""
    ).fetchall()
    result = []
    for r in rows:
        d = _to_dict(r)
        if d["id"] not in standalone:
            result.append(d)
    return result


def insert_suggestion(
    *,
    tx_id: str,
    pattern: str,
    category: str,
    reasoning: str,
    match_count: int,
) -> str:
    sid = uuid.uuid4().hex[:16]
    _db().execute(
        """INSERT INTO rule_suggestions
           (id, tx_id, pattern, category, reasoning, match_count, status, suggested_at)
           VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)""",
        (sid, tx_id, pattern, category, reasoning, match_count, _now()),
    )
    _db().commit()
    return sid


def get_suggestion(sid: str) -> dict[str, Any] | None:
    row = _db().execute(
        "SELECT * FROM rule_suggestions WHERE id=?", (sid,)
    ).fetchone()
    return {k: row[k] for k in row.keys()} if row else None


def set_suggestion_status(sid: str, status: str) -> bool:
    r = _db().execute(
        "UPDATE rule_suggestions SET status=?, decided_at=? WHERE id=? AND status='pending'",
        (status, _now(), sid),
    )
    _db().commit()
    return r.rowcount > 0


def suggestion_acceptance_rate() -> dict[str, int]:
    rows = _db().execute(
        "SELECT status, COUNT(*) AS n FROM rule_suggestions GROUP BY status"
    ).fetchall()
    return {r["status"]: r["n"] for r in rows}


def recategorize_rule_rows(rules: list) -> tuple[int, int]:
    """Re-apply categorization rules to all rule-source rows.

    Returns (rows_processed, rows_changed).
    """
    from categorize import categorize as _cat

    conn = _db()
    db_rows = conn.execute(
        "SELECT * FROM transactions WHERE category_source='rule'"
    ).fetchall()
    dicts = [_to_dict(r) for r in db_rows]
    before = {d["id"]: d["category"] for d in dicts}
    _cat(dicts, rules)

    changed = 0
    now = _now()
    for d in dicts:
        if d["category"] != before[d["id"]]:
            conn.execute(
                "UPDATE transactions SET category=?, updated_at=? WHERE id=?",
                (d["category"], now, d["id"]),
            )
            changed += 1
    conn.commit()
    return len(dicts), changed


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _to_dict(row: sqlite3.Row) -> dict[str, Any]:
    """Reconstruct a full transaction dict from a DB row.

    raw_json holds the original parsed dict. DB columns override mutable fields
    (category, category_source) so UI edits are always reflected.
    """
    base: dict[str, Any] = {}
    if row["raw_json"]:
        try:
            base = json.loads(row["raw_json"])
        except (json.JSONDecodeError, TypeError):
            pass

    base.update(
        {
            "id": row["id"],
            "source": row["source"],
            "source_file": row["source_file"],
            "date": row["date"],
            "ym": row["ym"],
            "description": row["description"],
            "amount_idr": row["amount_idr"],
            "category": row["category"],
            "category_source": row["category_source"],
            "parent_order_id": row["parent_order_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
    )
    return base
