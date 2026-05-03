"""HTML report generator for the family-financials spending analysis."""
from __future__ import annotations

import calendar
import re
from datetime import datetime, date
from pathlib import Path
from typing import Any

import pandas as pd
from jinja2 import Environment, FileSystemLoader


# ---------------------------------------------------------------------------
# Merchant normalisation
# ---------------------------------------------------------------------------

# Patterns stripped from the right of a description to expose the bare merchant name.
# Applied left-to-right; each strips one "suffix layer".
_STRIP_PATTERNS = [
    # Grab-style: "Grab* A-948KQD5WXXCTAV JAKARTA PUSATIDN"  → "Grab*"
    r"\s+[A-Z0-9]{6,}\s+.+$",
    # Generic alphanumeric transaction ID: "TOKOPEDIA 231203T1234567"
    r"\s+\d{6}[A-Z0-9]+$",
    # Trailing city/country code e.g. "MERCHANT NAME JAKARTA IDN"
    r"\s+[A-Z]{3,}\s+[A-Z]{2,3}$",
    # Trailing numeric ID only: "MERCHANT 1234567890"
    r"\s+\d{7,}$",
    # Trailing date-like suffix "MERCHANT 231203"
    r"\s+\d{6}$",
]

_STRIP_RE = [re.compile(p) for p in _STRIP_PATTERNS]


def normalize_merchant(desc: str) -> str:
    """
    Collapse a raw transaction description into a bare merchant name.

    Strategy (applied in order):
    1. If the description contains an asterisk (Grab*, Shopee*, etc.) take
       everything up to and including the asterisk — that's the merchant prefix.
    2. Otherwise iteratively strip well-known suffix patterns (transaction IDs,
       city/country codes, long alphanumeric codes) from the right.
    3. Title-case the result for display consistency.
    """
    s = desc.strip()

    # Rule 1 — asterisk prefix (Grab*, GoPay*, Shopee*, etc.)
    m = re.match(r"^([^*]+\*)", s)
    if m:
        return m.group(1).strip()

    # Rule 2 — iteratively strip known suffix patterns
    changed = True
    while changed:
        changed = False
        for pat in _STRIP_RE:
            new = pat.sub("", s)
            if new != s:
                s = new.strip()
                changed = True

    return s.title()


# ---------------------------------------------------------------------------
# IDR formatter (registered as a Jinja2 filter)
# ---------------------------------------------------------------------------

def _fmt_idr(amount: float) -> str:
    """Format a float as Indonesian Rupiah with thousand separators, no decimals."""
    return f"Rp {abs(amount):,.0f}"


# ---------------------------------------------------------------------------
# Chart builders
# ---------------------------------------------------------------------------

# The trend chart is now rendered client-side as SVG (see templates/report.html.j2).
# This module only emits the data the chart needs: an ascending list of months.


# ---------------------------------------------------------------------------
# Core builder
# ---------------------------------------------------------------------------

def build_report_context(
    transactions: list[dict],
    audits: list[dict],
    webapp_mode: bool = False,
) -> dict:
    """
    Compute the full template context dict for the report. Pure function — does no IO.

    The same context is used by both the static HTML smoke test (build_report) and
    the FastAPI app. Each transaction must already carry:
      date (ISO str), description, amount_idr (float),
      is_credit (bool), source, source_file, category.
    Optional fields preserved if present:
      id (stable hash for HTMX endpoints), category_source ('rule' | 'manual').
    Rows with category == "Payment" are excluded from spending views.
    """
    df_all = pd.DataFrame(transactions)
    if df_all.empty:
        raise ValueError("transactions list is empty")

    df_all["date"] = pd.to_datetime(df_all["date"])
    df_all["ym"] = df_all["date"].dt.to_period("M").astype(str)

    # Spending view: exclude Payment category
    df = df_all[df_all["category"] != "Payment"].copy()
    # For spending KPIs: only positive amounts (actual spend, not refunds)
    df_spend = df[df["amount_idr"] > 0].copy()

    months = sorted(df_spend["ym"].unique())

    # ------------------------------------------------------------------
    # Window metadata
    # ------------------------------------------------------------------
    window_start = df_all["date"].min().strftime("%Y-%m-%d")
    window_end = df_all["date"].max().strftime("%Y-%m-%d")
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")

    # ------------------------------------------------------------------
    # Trend chart data — months ascending (oldest → newest). The chart
    # re-aggregates client-side from the DOM rows so it tracks filters.
    # The latest month is flagged `partial` whenever the data ends before
    # month-end, which is the normal case for a mid-cycle run.
    # ------------------------------------------------------------------
    chart_months = [
        {"ym": ym, "label_short": datetime.strptime(ym, "%Y-%m").strftime("%b %y")}
        for ym in months
    ]
    if chart_months:
        latest_ym = months[-1]
        y, m = (int(p) for p in latest_ym.split("-"))
        last_day = calendar.monthrange(y, m)[1]
        latest_max = df_spend[df_spend["ym"] == latest_ym]["date"].max()
        if pd.notna(latest_max) and latest_max.day < last_day:
            chart_months[-1]["partial"] = True
            chart_months[-1]["partial_through"] = latest_max.strftime("%b %d")

    # ------------------------------------------------------------------
    # Months list (for explorer chips) — chronological, oldest → newest.
    # ------------------------------------------------------------------
    def _ym_label(ym: str | None) -> str:
        if ym is None:
            return ""
        return datetime.strptime(ym, "%Y-%m").strftime("%b %Y")

    all_yms = sorted(df_all["ym"].unique())
    months_list = [
        {
            "ym": ym,
            "label": _ym_label(ym),
            # short label for chip pills, e.g. "Apr 26"
            "label_short": datetime.strptime(ym, "%Y-%m").strftime("%b %y"),
        }
        for ym in all_yms
    ]

    # ------------------------------------------------------------------
    # All-categories list (for explorer chips) — across the whole window,
    # spending only (excludes Payment), sorted by frequency desc.
    # ------------------------------------------------------------------
    if len(df):
        all_cat_grp = (
            df.groupby("category")
            .agg(count=("amount_idr", "count"), total=("amount_idr", "sum"))
            .sort_values("count", ascending=False)
            .reset_index()
        )
        all_categories = [
            c for c in all_cat_grp.to_dict("records")
            if not c["category"].startswith("_")
        ]
    else:
        all_categories = []

    # ------------------------------------------------------------------
    # Flat transaction list for the explorer (all rows, all months).
    # search_blob lowercases description+category+merchant for fast JS filter.
    # ------------------------------------------------------------------
    df_tx = df_all.sort_values("date", ascending=True).copy()
    df_tx["merchant_norm"] = df_tx["description"].apply(normalize_merchant)
    all_transactions = []
    for _, row in df_tx.iterrows():
        desc = str(row["description"])
        category = str(row["category"])
        merchant_norm = str(row["merchant_norm"])
        search_blob = f"{desc} {category} {merchant_norm}".lower()
        all_transactions.append({
            "id": row.get("id", ""),
            "date": row["date"].strftime("%Y-%m-%d"),
            "ym": row["ym"],
            "description": desc,
            "merchant_norm": merchant_norm,
            "category": category,
            "category_source": row.get("category_source", "rule"),
            "source": row.get("source", ""),
            "amount_idr": float(row["amount_idr"]),
            "search_blob": search_blob,
        })

    # Total for the explorer's "showing X · Rp Y" line — spending only (positives).
    all_transactions_total = float(
        sum(t["amount_idr"] for t in all_transactions if t["amount_idr"] > 0 and t["category"] != "Payment")
    )

    # ------------------------------------------------------------------
    # Audit table
    # ------------------------------------------------------------------
    audit_rows: list[dict] = []
    audit_cols: list[str] = []

    if audits:
        # Gather all unique keys (preserve insertion order)
        all_keys: list[str] = []
        seen: set[str] = set()
        for a in audits:
            for k in a:
                if k not in seen:
                    all_keys.append(k)
                    seen.add(k)
        audit_cols = all_keys

        for a in audits:
            row: dict[str, Any] = {k: a.get(k, "") for k in all_keys}
            # CIMB flag: parsed_debits_total - bank_purchases - bank_fees != 0
            try:
                diff = (
                    float(row.get("parsed_debits_total", 0) or 0)
                    - float(row.get("bank_purchases", 0) or 0)
                    - float(row.get("bank_fees", 0) or 0)
                )
                row["_flagged"] = abs(diff) > 0.01
            except (TypeError, ValueError):
                row["_flagged"] = False
            audit_rows.append(row)

    return dict(
        generated_at=generated_at,
        window_start=window_start,
        window_end=window_end,
        webapp_mode=webapp_mode,
        today=date.today().isoformat(),
        chart_months=chart_months,
        months_list=months_list,
        all_categories=all_categories,
        all_transactions=all_transactions,
        all_transactions_total=all_transactions_total,
        audit_cols=audit_cols,
        audit_rows=audit_rows,
    )


def build_report(
    transactions: list[dict],
    audits: list[dict],
    out_path: "str | Path",
) -> Path:
    """Render the report to a self-contained HTML file (used by analyze.py and tests)."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    ctx = build_report_context(transactions, audits)

    template_dir = Path(__file__).parent / "templates"
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=True,
    )
    env.filters["idr"] = _fmt_idr

    template = env.get_template("report.html.j2")
    html = template.render(**ctx)

    out_path.write_text(html, encoding="utf-8")
    return out_path


# ---------------------------------------------------------------------------
# Smoke test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import random
    from datetime import timedelta

    random.seed(42)

    CATEGORIES = ["Food & Dining", "Transport", "Shopping", "Health", "Entertainment"]
    MERCHANTS = [
        "Grab* A-948KQD5WXXCTAV JAKARTA PUSATIDN",
        "GOJEK 231203T9876543",
        "TOKOPEDIA 1234567890",
        "SHOPEE* B-XYZABC SURABAYA IDN",
        "ALFAMART 0123 JAKARTA IDN",
        "INDOMARET POS 456 BANDUNG IDN",
        "MCDONALD S 12345678",
        "KFC MALL TAMAN ANGGREK 78901",
        "NETFLIX COM 654321",
        "SPOTIFY AB 112233",
        "RS PONDOK INDAH JAKARTA IDN",
        "APOTEK K24 JAKARTA IDN",
        "PERTAMINA 001 JAKARTA SELATAN",
        "BPJS KESEHATAN 9988776655",
        "LAZADA 2024010199887766",
    ]

    base_date = date(2026, 1, 15)
    transactions = []

    for i in range(50):
        offset_days = random.randint(0, 89)  # ~3 months
        tx_date = base_date + timedelta(days=offset_days)
        category = random.choice(CATEGORIES)
        merchant_desc = random.choice(MERCHANTS)
        amount = round(random.uniform(15_000, 500_000), 0)

        transactions.append({
            "date": tx_date.isoformat(),
            "description": merchant_desc,
            "amount_idr": amount,
            "is_credit": False,
            "source": "cimb",
            "source_file": f"statement_{tx_date.strftime('%Y%m')}.pdf",
            "category": category,
        })

    # Add a couple of refunds
    for i in range(3):
        refund_date = base_date + timedelta(days=random.randint(10, 80))
        transactions.append({
            "date": refund_date.isoformat(),
            "description": "REFUND TOKOPEDIA 9988001122",
            "amount_idr": -random.randint(20_000, 100_000),
            "is_credit": True,
            "source": "cimb",
            "source_file": "statement_202602.pdf",
            "category": "Shopping",
        })

    # Add Payment rows (should be excluded from spend views)
    for i in range(2):
        pay_date = base_date + timedelta(days=random.randint(0, 89))
        transactions.append({
            "date": pay_date.isoformat(),
            "description": "PAYMENT-THANK YOU",
            "amount_idr": 1_500_000,
            "is_credit": True,
            "source": "cimb",
            "source_file": "statement_202602.pdf",
            "category": "Payment",
        })

    # Synthetic audit records (CIMB-style)
    audits = [
        {
            "source_file": "statement_202601.pdf",
            "statement_date": "2026-01-25",
            "row_count": 20,
            "parsed_debits_total": 3_450_000.0,
            "parsed_cr_total": 1_500_000.0,
            "parsed_payments": 1_500_000.0,
            "parsed_net_change": 1_950_000.0,
            "bank_purchases": 3_450_000.0,  # balanced
            "bank_fees": 0.0,
        },
        {
            "source_file": "statement_202602.pdf",
            "statement_date": "2026-02-25",
            "row_count": 18,
            "parsed_debits_total": 2_980_500.0,
            "parsed_cr_total": 1_500_000.0,
            "parsed_payments": 1_500_000.0,
            "parsed_net_change": 1_480_500.0,
            "bank_purchases": 2_900_000.0,  # mismatch → flag
            "bank_fees": 50_000.0,
        },
        {
            "source_file": "statement_202603.pdf",
            "statement_date": "2026-03-25",
            "row_count": 15,
            "parsed_debits_total": 1_820_000.0,
            "parsed_cr_total": 0.0,
            "parsed_payments": 0.0,
            "parsed_net_change": 1_820_000.0,
            "bank_purchases": 1_820_000.0,
            "bank_fees": 0.0,
        },
    ]

    out = Path(__file__).parent / "output" / "test_report.html"
    result = build_report(transactions, audits, out)
    print(f"Report written to: {result}")
    print(f"File size: {result.stat().st_size:,} bytes ({result.stat().st_size / 1_048_576:.2f} MB)")

    # Minimal validation
    html_text = result.read_text(encoding="utf-8")
    checks = {
        "Statement-run masthead removed": 'class="runs"' not in html_text and 'id="headline"' not in html_text,
        "TOC sidebar removed":      'class="toc"' not in html_text,
        "Owners section removed":   'id="owners"' not in html_text,
        "Density toggle removed":   'tx__density' not in html_text,
        "Trend SVG container":      'id="trend-chart"' in html_text,
        "Trend data script":        'id="trend-data"' in html_text,
        "Trend partial-month flagged": '"partial": true' in html_text,
        "No Plotly bundle":         "plotly" not in html_text.lower(),
        "Transaction explorer present": 'id="tx-table"' in html_text and 'id="tx-search"' in html_text,
        "Date column defaults to ASC": 'data-sort="date" class="is-sorted" data-dir="asc"' in html_text,
        "Filter dropdowns present": (
            'id="filter-months"' in html_text
            and 'id="filter-cats"' in html_text
            and 'class="filter__panel"' in html_text
        ),
        "Multi-select via checkboxes": '<input type="checkbox" data-month="all"' in html_text,
        "No leftover .chip markup":  'class="chip' not in html_text,
        "Filter bar always sticky":  'class="filterbar"' in html_text and 'aria-hidden="true"' not in html_text,
        "Static report has NO Add form": 'id="filter-add"' not in html_text,
        "Audit shows only when flagged": (
            'id="audit"' in html_text and 'class="flag"' in html_text
        ),
        "Editorial fonts loaded":   "Fraunces" in html_text and "Inter+Tight" in html_text,
    }

    print("\nValidation checks:")
    all_pass = True
    for desc, ok in checks.items():
        status = "PASS" if ok else "FAIL"
        if not ok:
            all_pass = False
        print(f"  [{status}] {desc}")

    print(f"\nAll checks passed: {all_pass}")
