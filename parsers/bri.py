"""Parse BRI (Bank Rakyat Indonesia) credit-card statement PDFs.

Transaction-line format (newer statements, post ~Oct 2025):
  DD-MM-YYYY DD-MM-YYYY <Type> <Country> <City> <Desc> <Currency> <FX> <FX> <amount>[CR]

Transaction-line format (older statements, ~Oct 2025 and before):
  DD-MM-YYYY DD-MM-YYYY <Desc> <City> <Currency> <FX> <FX> <amount>[CR]

Amounts use Indonesian notation: dots are thousands separators, no decimal part
(e.g. '93.500' = 93,500 IDR, '1.426.994' = 1,426,994 IDR).
Credits end with 'CR' immediately after the amount (no space).

The statement-date header line looks like:
  4359-72XX-XXXX-3400 DD-MM-YYYY DD-MM-YYYY ...  (billing date = second date)
"""
from __future__ import annotations

import io
import re
from datetime import datetime, date
from pathlib import Path
from typing import Optional

import pikepdf
import pdfplumber

# Import Transaction from cimb to guarantee identical schema
from parsers.cimb import Transaction

# BRI statement PDFs are password-protected. The password lives in the
# BRI_PDF_PASSWORD env var (loaded from .env in development) — never in source.
import os as _os
_PDF_PASSWORD = _os.getenv("BRI_PDF_PASSWORD", "")

# Matches transaction rows.  Both format variants share the same tail:
#   IDR|USD|...  <fx_or_0>  <fx_or_0>  <idr_amount>[CR]
# The idr_amount uses dots as thousand-separators only (no decimal part).
#
# Capturing groups:
#   1 tx_date   DD-MM-YYYY
#   2 post_date DD-MM-YYYY
#   3 desc      everything between the two dates and the currency marker
#   4 amount    e.g. 93.500 or 1.426.994
#   5 CR flag   'CR' or None
_TX_RE = re.compile(
    r"^(\d{2}-\d{2}-\d{4})\s+(\d{2}-\d{2}-\d{4})\s+"  # two dates
    r"(.+?)\s+"                                          # description (lazy)
    r"(?:IDR|USD|EUR|GBP|SGD|AUD|JPY|MYR|SAR|CHF|CAD|HKD|CNY|KRW|THB)"
    r".*?"                                               # optional fx columns
    r"\s+([\d.]+)(CR)?\s*$",                             # amount + optional CR
    re.IGNORECASE,
)

# Statement date: the 2-date header line on page 2+
# e.g. "4359-72XX-XXXX-3400 15-04-2026 02-05-2026 ..."
_STMT_DATE_RE = re.compile(
    r"4359-72XX-XXXX-3400\s+(\d{2}-\d{2}-\d{4})\s+(\d{2}-\d{2}-\d{4})"
)

# "Tagihan Bulan ini X" — the bank-stated current-bill total
_TAGIHAN_RE = re.compile(r"Tagihan Bulan ini\s+([\d.]+)")


def _idr(s: str) -> float:
    """Convert Indonesian-dotted integer string to float.

    BRI amounts like '93.500', '1.426.994' are integers with dots as
    thousands separators — there is no decimal part in the IDR column.
    """
    return float(s.replace(".", ""))


def _parse_date(s: str) -> date:
    """Parse DD-MM-YYYY string."""
    return datetime.strptime(s, "%d-%m-%Y").date()


def _statement_date(full_text: str, pdf_path: Path) -> date:
    """Return the billing/statement date (the 'cycle end' date)."""
    m = _STMT_DATE_RE.search(full_text)
    if m:
        # group(1) = cycle-start date, group(2) = due date
        # Use group(1) as the statement date (when the cycle closed).
        return _parse_date(m.group(1))
    # Fallback: try to infer from filename prefix e.g. 076724_Billing_Statement
    # which doesn't directly encode a date — just raise.
    raise ValueError(
        f"Cannot find statement date header in {pdf_path.name}. "
        "Expected line matching '4359-72XX-XXXX-3400 DD-MM-YYYY DD-MM-YYYY ...'"
    )


def _clean_desc(raw_desc: str) -> str:
    """Strip leading type tokens (Retail, Credit) and normalise whitespace."""
    # Some lines start with "Retail IDN", "Credit IDN", "Retail USA", etc.
    desc = re.sub(r"^(Retail|Credit)\s+[A-Z]{2,3}\s+", "", raw_desc, flags=re.IGNORECASE)
    # Remove trailing fx artefacts like "IDR 0.00 0.00" that might bleed in
    desc = re.sub(r"\s+$", "", desc)
    return re.sub(r"\s+", " ", desc).strip()


def _open_pdf(path: Path) -> pdfplumber.PDF:
    """Decrypt and return a pdfplumber handle (caller must close)."""
    if not _PDF_PASSWORD:
        raise RuntimeError(
            "BRI_PDF_PASSWORD env var is not set. Add it to your .env file."
        )
    with pikepdf.open(str(path), password=_PDF_PASSWORD) as pk:
        buf = io.BytesIO()
        pk.save(buf)
        buf.seek(0)
    return pdfplumber.open(buf)


def parse(
    pdf_path: str | Path,
) -> tuple[list[Transaction], dict]:
    """Return (transactions, audit_meta) for one BRI statement PDF.

    Parameters
    ----------
    pdf_path:
        Path to the password-protected BRI billing statement PDF.

    Returns
    -------
    transactions:
        List of Transaction dataclass instances matching the CIMB schema.
    audit_meta:
        Dict with row counts, debit/credit totals, bank-stated totals, and
        reconciliation diff.  All monetary values are in IDR.
    """
    pdf_path = Path(pdf_path)
    with _open_pdf(pdf_path) as pdf:
        full_text = "\n".join((p.extract_text() or "") for p in pdf.pages)

    stmt_date = _statement_date(full_text, pdf_path)

    rows: list[Transaction] = []
    for line in full_text.splitlines():
        m = _TX_RE.match(line)
        if not m:
            continue
        tx_raw, post_raw, desc_raw, amt_str, cr_flag = m.groups()
        try:
            tx_dt = _parse_date(tx_raw)
            post_dt = _parse_date(post_raw)
        except ValueError:
            continue  # malformed date — skip

        desc = _clean_desc(desc_raw)
        amount = _idr(amt_str)

        # Zero-amount lines are noise (header artefacts with '0.00 0.00')
        if amount == 0.0:
            continue

        rows.append(
            Transaction(
                date=tx_dt,
                posting_date=post_dt,
                description=desc,
                amount_idr=amount,
                is_credit=bool(cr_flag),
                source="bri",
                source_file=pdf_path.name,
                raw=line.strip(),
            )
        )

    # Bank-stated total from "Tagihan Bulan ini X"
    bank_total: Optional[float] = None
    tm = _TAGIHAN_RE.search(full_text)
    if tm:
        bank_total = _idr(tm.group(1))

    debits = sum(r.amount_idr for r in rows if not r.is_credit)
    credits = sum(r.amount_idr for r in rows if r.is_credit)
    # Payments = credit rows with PAYMENT in description (repayment of previous month's bill)
    payments = sum(r.amount_idr for r in rows if r.is_credit and "PAYMENT" in r.description.upper())
    # Refunds = credits that are not payments (merchant refunds, etc.)
    refunds = sum(r.amount_idr for r in rows if r.is_credit and "PAYMENT" not in r.description.upper())
    # "Tagihan Bulan ini" = new charges minus refunds (payments are excluded — they clear old balance)
    parsed_tagihan = round(debits - refunds, 2)

    audit: dict = {
        "source_file": pdf_path.name,
        "statement_date": stmt_date.isoformat(),
        "row_count": len(rows),
        "parsed_debits_total": round(debits, 2),
        "parsed_credits_total": round(credits, 2),
        "parsed_payments_total": round(payments, 2),
        "parsed_refunds_total": round(refunds, 2),
        "parsed_net_change": round(debits - credits, 2),
        "parsed_tagihan_bulan_ini": parsed_tagihan,
    }
    if bank_total is not None:
        audit["bank_tagihan_bulan_ini"] = bank_total
        # Reconciliation: parsed tagihan (debits - refunds) must equal bank-stated tagihan
        audit["reconciliation_diff"] = round(parsed_tagihan - bank_total, 2)

    return rows, audit


# ---------------------------------------------------------------------------
# Smoke test
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import sys
    import json

    paths = sys.argv[1:]
    if not paths:
        print("Usage: python -m parsers.bri <pdf> [<pdf> ...]")
        sys.exit(1)

    for path in paths:
        try:
            txs, audit = parse(path)
        except Exception as exc:
            print(f"\n=== {path} — ERROR: {exc} ===")
            continue

        print(f"\n=== {path} ===")
        print(json.dumps(audit, indent=2))
        print("First 5 transactions:")
        for t in txs[:5]:
            print(" ", t.to_dict())
        print(f"... {len(txs)} total rows")
