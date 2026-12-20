"""Bulk historical cache via yfinance (Yahoo Finance).

Much faster + deeper (20-30 yrs) than Angel's rate-limited historical API, and
covers NSE (.NS) and BSE (.BO) — including BSE-only stocks. Angel stays the LIVE
source (LTP, holdings, orders); this just fills the candle cache.

    cd backend && .venv/bin/python scripts/build_cache_yf.py --years 12 --batch 60
"""

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import yfinance as yf  # noqa: E402
from sqlalchemy import delete  # noqa: E402

from app.data.history import is_junk_symbol  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.models import Candle  # noqa: E402
from app.services import instruments as inst_svc  # noqa: E402


def yahoo_ticker(inst) -> str:
    """NSE 'RELIANCE-EQ' -> 'RELIANCE.NS'; BSE uses the scrip code (= Angel token) '.BO'."""
    if inst.exchange == "NSE":
        return f"{inst.symbol.split('-')[0]}.NS"
    return f"{inst.token}.BO"


def _chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", default="12")
    ap.add_argument("--batch", type=int, default=60)
    ap.add_argument("--exchange", default="", help="NSE | BSE | '' (both)")
    ap.add_argument("--limit", type=int, default=0, help="cap #tickers (0 = all), for testing")
    args = ap.parse_args()

    init_db()
    db = SessionLocal()
    uni = [i for i in inst_svc.tradable_universe(db) if not is_junk_symbol(i.symbol)]
    if args.exchange:
        uni = [i for i in uni if i.exchange == args.exchange]

    tmap: dict[str, object] = {}
    for i in uni:
        tmap.setdefault(yahoo_ticker(i), i)   # first listing wins
    tickers = list(tmap.keys())
    if args.limit:
        tickers = tickers[: args.limit]
    print(f"{len(tickers)} tickers | period {args.years}y | batch {args.batch}", flush=True)

    period = f"{args.years}y"
    processed = fetched = candles = 0
    for chunk in _chunks(tickers, args.batch):
        try:
            data = yf.download(chunk, period=period, interval="1d", group_by="ticker",
                               auto_adjust=True, progress=False, threads=True)
        except Exception as exc:  # noqa: BLE001
            print(f"  batch error: {str(exc)[:60]}", flush=True)
            processed += len(chunk)
            continue

        single = len(chunk) == 1
        for tk in chunk:
            processed += 1
            try:
                df = data if single else data[tk]
            except Exception:
                continue
            if df is None or df.empty:
                continue
            df = df.dropna()
            if df.empty:
                continue
            inst = tmap[tk]
            rows = []
            for idx, r in df.iterrows():
                try:
                    vol = r["Volume"]
                    rows.append(Candle(
                        token=inst.token, exchange=inst.exchange, symbol=inst.symbol,
                        date=str(idx.date())[:10], open=float(r["Open"]), high=float(r["High"]),
                        low=float(r["Low"]), close=float(r["Close"]),
                        volume=int(vol) if not pd.isna(vol) else 0,
                    ))
                except Exception:
                    continue
            if not rows:
                continue
            db.execute(delete(Candle).where(Candle.token == inst.token,
                                            Candle.exchange == inst.exchange))
            db.bulk_save_objects(rows)
            db.commit()
            fetched += 1
            candles += len(rows)
        print(f"  {processed}/{len(tickers)} processed | {fetched} cached | {candles} candles", flush=True)

    print(f"DONE: {fetched}/{len(tickers)} stocks cached, {candles} candles.", flush=True)


if __name__ == "__main__":
    main()
