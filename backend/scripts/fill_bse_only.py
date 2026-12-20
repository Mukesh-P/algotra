"""Fetch cache for BSE-ONLY equities (companies not listed on NSE, not already
cached, and not bonds). Skips dual-listed names to avoid duplicate leaderboard
rows. Many BSE-only microcaps have no data on Yahoo — those are silently skipped.

Fetches ONE ticker at a time: Yahoo's batch endpoint is unreliable for '.BO'
scrip codes (it truncates to a single bar), whereas single requests return full
history. Slower but correct.

    cd backend && .venv/bin/python -m scripts.fill_bse_only --years 12
"""

from __future__ import annotations

import argparse
import time

import pandas as pd
import yfinance as yf
from sqlalchemy import delete, distinct, select

from app.data.history import is_junk_symbol
from app.database import SessionLocal, init_db
from app.models import Candle, Instrument


def _norm(n: str | None) -> str:
    return (n or "").upper().replace("LIMITED", "").replace("LTD", "").replace(".", "").replace(" ", "").strip()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", default="12")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--min-bars", type=int, default=150, help="skip stocks with less history than this")
    ap.add_argument("--sleep", type=float, default=0.4)
    args = ap.parse_args()

    init_db()
    db = SessionLocal()
    cached = {s for (s,) in db.execute(select(distinct(Candle.symbol))).all()}

    nse_names: set[str] = set()
    for sym, name in db.execute(
        select(Instrument.symbol, Instrument.name).where(
            Instrument.exchange == "NSE", Instrument.symbol.like("%-EQ"))
    ).all():
        nse_names.add(_norm(name))
        nse_names.add(_norm(sym.replace("-EQ", "")))

    # BSE-only, not cached, not junk, not dual-listed.
    targets: list[Instrument] = []
    for inst in db.scalars(select(Instrument).where(Instrument.exchange == "BSE")).all():
        if inst.symbol in cached or is_junk_symbol(inst.symbol):
            continue
        if _norm(inst.name) in nse_names or _norm(inst.symbol) in nse_names:
            continue
        targets.append(inst)

    tmap = {f"{i.token}.BO": i for i in targets}
    tickers = list(tmap.keys())
    if args.limit:
        tickers = tickers[: args.limit]
    print(f"{len(tickers)} BSE-only tickers to fetch (single-request) | period {args.years}y", flush=True)

    period = f"{args.years}y"
    processed = fetched = candles = thin = nodata = 0
    for tk in tickers:
        processed += 1
        inst = tmap[tk]
        try:
            df = yf.download(tk, period=period, interval="1d", auto_adjust=True,
                             progress=False, threads=False)
        except Exception:
            nodata += 1
            df = None
        if df is None or df.empty:
            nodata += 1
        else:
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df = df.dropna()
            if len(df) < args.min_bars:
                thin += 1
            else:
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
                if rows:
                    db.execute(delete(Candle).where(Candle.token == inst.token, Candle.exchange == inst.exchange))
                    db.bulk_save_objects(rows)
                    db.commit()
                    fetched += 1
                    candles += len(rows)
        if processed % 50 == 0:
            print(f"  {processed}/{len(tickers)} | cached {fetched} | thin {thin} | no-data {nodata} "
                  f"| {candles} candles", flush=True)
        time.sleep(args.sleep)

    print(f"DONE: {fetched}/{len(tickers)} BSE-only stocks cached (>= {args.min_bars} bars), "
          f"{candles} candles. Skipped: {thin} thin, {nodata} no-data.", flush=True)
    db.close()


if __name__ == "__main__":
    main()
