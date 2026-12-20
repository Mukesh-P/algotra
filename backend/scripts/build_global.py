"""Fetch + cache the GLOBAL (US) universe via yfinance under exchange='US'.
Registers each ticker as an Instrument and stores daily OHLCV in the candle cache.

    cd backend && .venv/bin/python -m scripts.build_global --years 12
"""

from __future__ import annotations

import argparse

import pandas as pd
import yfinance as yf
from sqlalchemy import delete, select

from app.data.global_universe import TICKER_LABEL, all_tickers, ticker_group
from app.database import SessionLocal, init_db
from app.models import Candle, Instrument

EXCH = "US"


def _register(db: Session, ticker: str) -> None:  # type: ignore[name-defined]
    inst = db.scalars(
        select(Instrument).where(Instrument.symbol == ticker, Instrument.exchange == EXCH)
    ).first()
    name = TICKER_LABEL.get(ticker, ticker)
    if inst is None:
        db.add(Instrument(token=ticker, symbol=ticker, name=name, exchange=EXCH))
    else:
        inst.name = name


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", default="12")
    args = ap.parse_args()

    init_db()
    from sqlalchemy.orm import Session  # noqa: F401
    db = SessionLocal()

    tickers = all_tickers()
    groups = ticker_group()
    print(f"Fetching {len(tickers)} US tickers, period {args.years}y …", flush=True)

    data = yf.download(tickers, period=f"{args.years}y", interval="1d",
                       group_by="ticker", auto_adjust=True, progress=False, threads=True)

    fetched = candles = 0
    for tk in tickers:
        try:
            df = data[tk] if len(tickers) > 1 else data
        except Exception:
            print(f"  {tk}: no data", flush=True)
            continue
        if df is None or df.empty:
            print(f"  {tk}: no data", flush=True)
            continue
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.dropna()
        if df.empty:
            continue
        _register(db, tk)
        rows = []
        for idx, r in df.iterrows():
            try:
                vol = r["Volume"]
                rows.append(Candle(
                    token=tk, exchange=EXCH, symbol=tk, date=str(idx.date())[:10],
                    open=float(r["Open"]), high=float(r["High"]), low=float(r["Low"]),
                    close=float(r["Close"]), volume=int(vol) if not pd.isna(vol) else 0,
                ))
            except Exception:
                continue
        if not rows:
            continue
        db.execute(delete(Candle).where(Candle.token == tk, Candle.exchange == EXCH))
        db.bulk_save_objects(rows)
        db.commit()
        fetched += 1
        candles += len(rows)
        print(f"  {tk} ({groups.get(tk, '?')}): {len(rows)} bars", flush=True)

    print(f"DONE: {fetched}/{len(tickers)} US tickers cached, {candles} candles.", flush=True)
    db.close()


if __name__ == "__main__":
    main()
