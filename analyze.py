"""End-to-end pipeline: parse PDFs → normalize → categorize → HTML report."""
from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

# Load .env before importing project modules — parsers/bri.py reads
# BRI_PDF_PASSWORD at import time.
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from parsers import cimb, bri, marketplace, city_hb
from normalize import normalize, to_dicts
from categorize import load_rules, categorize, UNCATEGORIZED
from dedup import dedup_cc_marketplace
from report import build_report
import manual as manual_store


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument(
        "--data-dir",
        default="data",
        help="Root data folder. Reads from <data-dir>/statements/{cimb,bri} and "
             "<data-dir>/marketplace. See CLAUDE.md for layout.",
    )
    p.add_argument("--out", default="output/report.html", help="Output HTML")
    p.add_argument("--categories", default="categories.yaml")
    # BRI password lives in the BRI_PDF_PASSWORD env var (.env). The CLI flag
    # exists for ad-hoc overrides but never carries a real default.
    p.add_argument("--bri-password", default=None)
    return p.parse_args()


def main() -> int:
    args = parse_args()
    data_dir = Path(args.data_dir)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    all_rows: list = []
    audits: list[dict] = []

    cimb_files = sorted((data_dir / "statements" / "cimb").glob("CC_Statement_*.pdf"))
    bri_files = sorted((data_dir / "statements" / "bri").glob("*_Billing_Statement_*.pdf"))

    for f in cimb_files:
        rows, a = cimb.parse(f)
        all_rows.extend(rows)
        audits.append(a)
        print(f"  cimb {f.name:55s} {a['row_count']:3d} rows")

    for f in bri_files:
        try:
            rows, a = bri.parse(f)
        except Exception as e:
            print(f"  bri  {f.name} FAILED: {e}", file=sys.stderr)
            continue
        all_rows.extend(rows)
        audits.append(a)
        print(f"  bri  {f.name:55s} {a['row_count']:3d} rows")

    # --- marketplace ingestion ------------------------------------------------
    marketplace_dir = data_dir / "marketplace"
    for filename, parser, label in [
        ("shopee_orders.json", marketplace.parse_shopee, "shopee"),
        ("tokopedia_orders.json", marketplace.parse_tokopedia, "toko"),
    ]:
        path = marketplace_dir / filename
        if path.exists():
            rows_m, a_m = parser(path)
            all_rows.extend(rows_m)
            audits.append(a_m)
            print(f"  {label:6s} {path.name:50s} {a_m['row_count']:3d} rows")

    if not all_rows:
        print(
            f"No transactions parsed. Check --data-dir (got {data_dir!s}). "
            f"Expected statements at {data_dir}/statements/{{cimb,bri}}/.",
            file=sys.stderr,
        )
        return 1

    city_hb_rows, city_hb_audit = city_hb.parse()
    all_rows.extend(city_hb_rows)
    audits.append(city_hb_audit)
    print(f"  city_hb synthetic installments          {city_hb_audit['row_count']:3d} rows")

    rows = to_dicts(all_rows)
    rows, norm_audit = normalize(rows)
    print(f"\nNormalize: {norm_audit['cr_pairs_dropped']} CR pairs netted; "
          f"{norm_audit['rows_out']}/{norm_audit['rows_in']} rows kept")

    # --- dedup CC vs marketplace ---------------------------------------------
    rows, dedup_audit = dedup_cc_marketplace(rows)
    print(f"Dedup:     {dedup_audit['cc_rows_dropped']} CC rows enriched by marketplace; "
          f"{dedup_audit['marketplace_rows_unmatched_dropped']} non-CC marketplace rows dropped (paid by other means)")

    rules = load_rules(args.categories)
    rows = categorize(rows, rules)

    # --- manual transactions --------------------------------------------------
    # User-entered rows skip parse/normalize/dedup/categorize — they already
    # carry a user-chosen category and a uuid id.
    manual_rows = manual_store.load_manual()
    if manual_rows:
        rows.extend(manual_rows)
        print(f"Manual:    {len(manual_rows)} user-entered rows appended")

    counts = Counter(r["category"] for r in rows)
    uncat = [r for r in rows if r["category"] == UNCATEGORIZED]
    print(f"Categorize: {len(counts)} categories, {len(uncat)} uncategorized")
    if len(uncat) > 5:
        print("  ⚠ Uncategorized rows (first 10):")
        for r in uncat[:10]:
            print(f"    {r['date']}  {r['description'][:80]}  {r['amount_idr']:,.0f}")

    out_dir = out_path.parent
    _write_csv(out_dir / "transactions.csv", rows)
    if uncat:
        _write_csv(out_dir / "uncategorized.csv", uncat)
        print(f"  → uncategorized.csv ({len(uncat)} rows) — refine categories.yaml and rerun")

    build_report(rows, audits + [{"normalize": norm_audit}, {"dedup": dedup_audit}], out_path)
    print(f"\nReport: {out_path}")
    return 0


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    keys = list(rows[0].keys())
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        for r in rows:
            w.writerow(r)


if __name__ == "__main__":
    sys.exit(main())
