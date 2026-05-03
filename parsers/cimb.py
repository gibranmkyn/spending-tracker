"""Parse CIMB Niaga Syariah credit-card statement PDFs."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pdfplumber

ROW_RE = re.compile(
    r"^\s*(\d{2}/\d{2})\s+(\d{2}/\d{2})\s+(.+?)\s+([\d,]+\.\d{2})(\s+CR)?\s*$"
)
STMT_DATE_RE = re.compile(r"Tgl\.\s*Statement\s*(\d{2}/\d{2}/\d{2})")
RINGKASAN_RE = re.compile(
    r"MC PLAT\.\s*SYARIAH REGULER"
    + r"\s+([\d,]+\.\d{2})" * 6
)


@dataclass
class Transaction:
    date: date
    posting_date: date
    description: str
    amount_idr: float
    is_credit: bool
    source: str
    source_file: str
    raw: str
    parent_order_id: str | None = None  # set for marketplace line-items; groups items per order for dedup

    def to_dict(self) -> dict:
        d = self.__dict__.copy()
        d["date"] = self.date.isoformat()
        d["posting_date"] = self.posting_date.isoformat()
        return d


def _amount(s: str) -> float:
    return float(s.replace(",", ""))


def _infer_year(dm: str, stmt_date: date) -> date:
    day, month = (int(x) for x in dm.split("/"))
    year = stmt_date.year if month <= stmt_date.month else stmt_date.year - 1
    return date(year, month, day)


def _statement_summary(text: str) -> dict | None:
    """Pull the RINGKASAN TAGIHAN row (page 4) for parser audit."""
    # The page-1 PERINCIAN TAGIHAN row also starts with "MC PLAT. SYARIAH REGULER"
    # but has only 4 numbers; the page-4 RINGKASAN row has 6. Match the 6-column form.
    m = RINGKASAN_RE.search(text)
    if not m:
        return None
    g = [_amount(x) for x in m.groups()]
    return {
        "previous_balance": g[0],
        "purchases": g[1],
        "cash_advance": g[2],
        "available_limit": g[3],
        "payments": g[4],
        "fees": g[5],
    }


def parse(pdf_path: str | Path) -> tuple[list[Transaction], dict]:
    """Return (transactions, audit_meta) for one CIMB statement PDF."""
    pdf_path = Path(pdf_path)
    with pdfplumber.open(pdf_path) as pdf:
        full_text = "\n".join((p.extract_text() or "") for p in pdf.pages)

    m = STMT_DATE_RE.search(full_text)
    if not m:
        raise ValueError(f"No 'Tgl. Statement' header found in {pdf_path.name}")
    stmt_date = datetime.strptime(m.group(1), "%d/%m/%y").date()

    rows: list[Transaction] = []
    for line in full_text.splitlines():
        rm = ROW_RE.match(line)
        if not rm:
            continue
        tx_dm, post_dm, desc, amt, cr = rm.groups()
        desc = re.sub(r"\s+", " ", desc).strip()
        rows.append(
            Transaction(
                date=_infer_year(tx_dm, stmt_date),
                posting_date=_infer_year(post_dm, stmt_date),
                description=desc,
                amount_idr=_amount(amt),
                is_credit=bool(cr),
                source="cimb",
                source_file=pdf_path.name,
                raw=line.strip(),
            )
        )

    summary = _statement_summary(full_text) or {}
    debits = sum(r.amount_idr for r in rows if not r.is_credit)
    cr = sum(r.amount_idr for r in rows if r.is_credit)
    payments = sum(
        r.amount_idr for r in rows
        if r.is_credit and r.description.startswith("PAYMENT-THANK YOU")
    )
    audit = {
        "source_file": pdf_path.name,
        "statement_date": stmt_date.isoformat(),
        "row_count": len(rows),
        "parsed_debits_total": round(debits, 2),
        "parsed_cr_total": round(cr, 2),
        "parsed_payments": round(payments, 2),
        "parsed_net_change": round(debits - cr, 2),
        **{f"bank_{k}": v for k, v in summary.items()},
    }
    return rows, audit


if __name__ == "__main__":
    import sys, json

    for path in sys.argv[1:]:
        txs, audit = parse(path)
        print(f"\n=== {path} ===")
        print(json.dumps(audit, indent=2))
        for t in txs[:5]:
            print(t.to_dict())
        print(f"... {len(txs)} total rows")
