"""Best-effort scraper for promoter / FII / DII holdings from screener.in.

⚠️  Screener.in prohibits automated access in its terms, can IP-block you, and can
change its HTML at any time (which would silently break parsing). Treat this data
as UNVERIFIED: spot-check it, and never let a scraped screen silently gate LIVE
orders. It targets the cached NSE symbols priced <= --max-price and upserts the
latest-quarter holdings into the Fundamentals table.

    cd backend && .venv/bin/python scripts/scrape_screener.py --max-price 100 --limit 150 --replace
"""

import argparse
import pathlib
import random
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import requests  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.database import SessionLocal, init_db  # noqa: E402
from app.models import Candle, Fundamentals  # noqa: E402
from app.services import screening  # noqa: E402
from app.services.screener import UA, fetch  # noqa: E402


def target_symbols(db, min_price=None, max_price=None, limit: int = 10000) -> list[tuple[str, str]]:
    """Cached NSE symbols within [min_price, max_price] → [(angel_symbol, nse_code)]."""
    last: dict[str, tuple[float, str]] = {}
    for sym, close, date in db.execute(
        select(Candle.symbol, Candle.close, Candle.date).where(Candle.exchange == "NSE")
    ).all():
        if sym not in last or date > last[sym][1]:
            last[sym] = (close, date)
    picks = []
    for s, (c, _d) in last.items():
        if c <= 0:
            continue
        if min_price is not None and c < min_price:
            continue
        if max_price is not None and c > max_price:
            continue
        picks.append((s, c))
    # highest-priced first: established companies (which actually have Screener
    # fundamentals + institutional holders) get covered before the penny/SME tail.
    picks.sort(key=lambda x: -x[1])
    return [(s, s.replace("-EQ", "")) for s, _c in picks[:limit]]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-price", type=float, default=None)
    ap.add_argument("--max-price", type=float, default=None)
    ap.add_argument("--limit", type=int, default=10000)
    ap.add_argument("--replace", action="store_true")
    ap.add_argument("--min-delay", type=float, default=2.5, help="seconds between requests")
    args = ap.parse_args()

    init_db()
    db = SessionLocal()
    targets = target_symbols(db, args.min_price, args.max_price, args.limit)
    print(f"Scraping {len(targets)} cached NSE symbols for P/E + shareholding "
          f"(~{args.min_delay:g}s each — be patient, and expect some blocks).")

    session = requests.Session()
    session.headers["User-Agent"] = UA
    if args.replace:
        screening.clear(db)

    # Resume: skip symbols that already have the newest field (public_pct), so a
    # re-run back-fills stocks scraped before public/others were captured.
    done = {s for (s,) in db.query(Fundamentals.symbol).filter(Fundamentals.public_pct.isnot(None)).all()}
    todo = [(sym, code) for sym, code in targets if sym not in done]
    print(f"{len(todo)} to scrape ({len(done)} already done)", flush=True)

    rows, ok, fail = [], 0, 0
    for i, (sym, code) in enumerate(todo, 1):
        sh = fetch(code, session)
        if sh and any(k in sh for k in ("promoter_pct", "fii_pct", "dii_pct", "pe", "roe", "roce", "sales_growth", "profit_growth")):
            rows.append({"nse_code": code, **sh})
            ok += 1
        else:
            fail += 1
        if len(rows) >= 25:  # commit incrementally: progress persists + is visible
            screening.upsert(db, rows)
            rows = []
            print(f"  {i}/{len(todo)} | scraped {ok} | universe {screening.count(db)}", flush=True)
        time.sleep(args.min_delay + random.random())

    if rows:
        screening.upsert(db, rows)
    print(f"Done: scraped {ok}, failed {fail}. Universe: {screening.count(db)}", flush=True)
    db.close()


if __name__ == "__main__":
    main()
