"""Import a Screener.in export (the screened stock list) into Algotra.

Screener.in has no API and prohibits scraping — so build your screen on the
site, export the results, save as CSV, and run:

    cd backend && .venv/bin/python scripts/import_screener.py ~/Downloads/screen.csv --replace

Column headers are auto-detected (case-insensitive). It looks for an NSE code /
symbol column to match against Angel instruments (most reliable); falls back to
BSE code, then company name. Promoter / FII / DII columns are stored if present.
"""

import argparse
import csv
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.database import SessionLocal, init_db  # noqa: E402
from app.services import screening  # noqa: E402


def _num(v):
    if v is None:
        return None
    s = str(v).strip().replace("%", "").replace(",", "")
    if s in ("", "-", "NA", "N/A"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _pick(headers, *keys, avoid=()):
    for h in headers:
        hl = h.lower()
        if any(a in hl for a in avoid):
            continue
        if any(k in hl for k in keys):
            return h
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", help="Path to the Screener.in export CSV")
    ap.add_argument("--replace", action="store_true", help="Clear the existing screened set first")
    args = ap.parse_args()

    init_db()
    with open(args.csv, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        h_nse = _pick(headers, "nse", "symbol", "ticker")
        h_bse = _pick(headers, "bse")
        h_name = _pick(headers, "name", avoid=("nse", "bse"))
        h_prom = _pick(headers, "prom")
        h_fii = _pick(headers, "fii")
        h_dii = _pick(headers, "dii")
        print(f"Detected columns → nse:{h_nse!r} bse:{h_bse!r} name:{h_name!r} "
              f"prom:{h_prom!r} fii:{h_fii!r} dii:{h_dii!r}")
        if not (h_nse or h_bse or h_name):
            print("ERROR: couldn't find a ticker/name column to match on.")
            sys.exit(1)
        rows = []
        for r in reader:
            rows.append({
                "nse_code": r.get(h_nse) if h_nse else None,
                "bse_code": r.get(h_bse) if h_bse else None,
                "name": r.get(h_name) if h_name else None,
                "promoter_pct": _num(r.get(h_prom)) if h_prom else None,
                "fii_pct": _num(r.get(h_fii)) if h_fii else None,
                "dii_pct": _num(r.get(h_dii)) if h_dii else None,
            })

    db = SessionLocal()
    if args.replace:
        screening.clear(db)
    res = screening.upsert(db, rows)
    print("Import result:", res)
    print("Screened universe size:", screening.count(db))
    if res["unmatched"]:
        print("Some rows didn't match an Angel NSE/BSE instrument — add an 'NSE Code' "
              "column to your export for reliable matching.")
    db.close()


if __name__ == "__main__":
    main()
