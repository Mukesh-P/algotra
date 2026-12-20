"""Fetch and cache daily OHLCV candles from Angel One for backtesting.

Angel's historical API is rate limited (~3 req/s), so `build_cache` throttles
and is resumable: symbols that already have data are skipped unless `force`.
Loading for the backtest happens entirely from the local SQLite cache.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from typing import Callable, Optional

import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..broker.angel import angel_client
from ..models import Candle

INTERVAL = "ONE_DAY"

# Substrings that identify Angel's rate-limit rejections (both the JSON
# {status:false, message:"Too many requests"} form and the raw-body form
# "Access denied because of exceeding access rate").
_RATE_LIMIT_MARKERS = ("too many requests", "access rate", "exceeding access", "ab1021")


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


def _is_rate_limit(msg: str) -> bool:
    m = (msg or "").lower()
    return any(k in m for k in _RATE_LIMIT_MARKERS)


_BOND_RE = re.compile(r"^\d+[A-Z&]+\d{2}[A-Z]?$")  # 755IRFC30, 11RSL26, 001HCCL29


def is_junk_symbol(symbol: str) -> bool:
    """Skip test scrips (NSETEST) and debt/bonds — which have no equity candles —
    so the fetch doesn't burn requests on them (e.g. 825REC30, SCCL211125).
    Real digit-prefixed stocks (3MINDIA, 360ONE, 5PAISA) are kept."""
    s = (symbol or "").upper().split("-")[0]
    if "TEST" in s:
        return True
    if _BOND_RE.match(s):
        return True
    if re.search(r"\d{6}$", s):  # date-suffixed debt, e.g. SCCL211125
        return True
    if re.fullmatch(r"\d{2}[A-Z]{3}", s):  # BSE fund-unit series, e.g. 08AGG, 11DPR
        return True
    return False


def _parse(resp: dict) -> list[dict]:
    out = []
    for r in resp.get("data") or []:
        # r = [timestamp, open, high, low, close, volume]
        out.append(
            {
                "date": str(r[0])[:10],
                "open": float(r[1]),
                "high": float(r[2]),
                "low": float(r[3]),
                "close": float(r[4]),
                "volume": int(r[5]),
            }
        )
    return out


def fetch_daily(
    exchange: str,
    token: str,
    start: datetime,
    end: datetime,
    retries: int = 4,
    backoff: float = 1.5,
) -> list[dict]:
    """Fetch daily candles, retrying with exponential backoff on rate limits."""
    last_err = "getCandleData failed"
    for attempt in range(retries + 1):
        try:
            resp = angel_client.get_candles(exchange, token, INTERVAL, _fmt(start), _fmt(end))
            if resp and resp.get("status"):
                return _parse(resp)
            last_err = (resp or {}).get("message") or "getCandleData failed"
        except Exception as exc:  # SDK raises on unparseable rate-limit bodies
            last_err = str(exc)
        if _is_rate_limit(last_err) and attempt < retries:
            time.sleep(backoff * (2 ** attempt))  # 1.5, 3, 6, 12s
            continue
        break
    raise RuntimeError(last_err)


def build_cache(
    db: Session,
    instruments: list,
    years: float = 3.0,
    throttle: float = 0.5,
    max_symbols: Optional[int] = None,
    force: bool = False,
    progress: Optional[Callable[[int, int, str], None]] = None,
) -> dict:
    end = datetime.now()
    start = end - timedelta(days=int(years * 365) + 7)
    # Drop exchange test scrips, then take the first max_symbols real names.
    clean = [i for i in instruments if not is_junk_symbol(i.symbol)]
    items = clean[:max_symbols] if max_symbols else clean

    processed = fetched = 0
    errors: list[str] = []
    for inst in items:
        processed += 1
        if not force:
            existing = db.scalar(
                select(func.count())
                .select_from(Candle)
                .where(Candle.token == inst.token, Candle.exchange == inst.exchange)
            )
            if existing and existing > int(years * 150):
                if progress:
                    progress(processed, len(items), f"{inst.symbol} (cached)")
                continue
        try:
            candles = fetch_daily(inst.exchange, inst.token, start, end)
        except Exception as exc:  # noqa: BLE001 - collect and continue
            errors.append(f"{inst.symbol}: {exc}")
            time.sleep(throttle)
            continue

        db.execute(
            delete(Candle).where(
                Candle.token == inst.token, Candle.exchange == inst.exchange
            )
        )
        db.bulk_save_objects(
            [
                Candle(
                    token=inst.token,
                    exchange=inst.exchange,
                    symbol=inst.symbol,
                    **c,
                )
                for c in candles
            ]
        )
        db.commit()
        fetched += 1
        if progress:
            progress(processed, len(items), inst.symbol)
        time.sleep(throttle)

    return {
        "processed": processed,
        "fetched": fetched,
        "error_count": len(errors),
        "errors": errors[:20],
    }


def load_ohlcv(db: Session, since: Optional[str] = None,
               exchanges: Optional[tuple] = None) -> dict[str, dict]:
    """Full OHLCV arrays per symbol (for the hybrid technical indicators).
    `exchanges` restricts to given markets (e.g. ('NSE','BSE') or ('US',))."""
    q = select(Candle.symbol, Candle.date, Candle.open, Candle.high,
               Candle.low, Candle.close, Candle.volume)
    if since:
        q = q.where(Candle.date >= since)
    if exchanges:
        q = q.where(Candle.exchange.in_(exchanges))
    rows = db.execute(q.order_by(Candle.symbol, Candle.date)).all()

    staged: dict[str, dict] = {}
    for sym, date, o, h, low, c, v in rows:
        d = staged.setdefault(sym, {"dates": [], "open": [], "high": [], "low": [], "close": [], "volume": []})
        d["dates"].append(date)
        d["open"].append(o)
        d["high"].append(h)
        d["low"].append(low)
        d["close"].append(c)
        d["volume"].append(v)

    out: dict[str, dict] = {}
    for sym, d in staged.items():
        out[sym] = {
            "dates": d["dates"],
            "open": np.asarray(d["open"], dtype=float),
            "high": np.asarray(d["high"], dtype=float),
            "low": np.asarray(d["low"], dtype=float),
            "close": np.asarray(d["close"], dtype=float),
            "volume": np.asarray(d["volume"], dtype=float),
        }
    return out


def cache_status(db: Session) -> dict:
    symbols = db.scalar(select(func.count(func.distinct(Candle.symbol)))) or 0
    rows = db.scalar(select(func.count()).select_from(Candle)) or 0
    lo, hi = db.execute(select(func.min(Candle.date), func.max(Candle.date))).one()
    return {"symbols": int(symbols), "candles": int(rows), "start": lo, "end": hi}


def load_price_data(
    db: Session, limit: Optional[int] = None, since: Optional[str] = None,
    exchanges: Optional[tuple] = None,
) -> dict[str, dict]:
    """Load cached candles into the shape run_backtest expects. `since`
    (YYYY-MM-DD) restricts to recent data — the scanner uses it so deep (20yr)
    history doesn't slow scoring; backtests omit it to use everything.
    `exchanges` restricts to given markets."""
    q = select(Candle.symbol, Candle.date, Candle.open, Candle.close)
    if since:
        q = q.where(Candle.date >= since)
    if exchanges:
        q = q.where(Candle.exchange.in_(exchanges))
    rows = db.execute(q.order_by(Candle.symbol, Candle.date)).all()

    staged: dict[str, dict] = {}
    for symbol, date, open_, close in rows:
        d = staged.setdefault(symbol, {"dates": [], "open": [], "close": []})
        d["dates"].append(date)
        d["open"].append(open_)
        d["close"].append(close)

    out: dict[str, dict] = {}
    for i, (symbol, d) in enumerate(staged.items()):
        if limit is not None and i >= limit:
            break
        out[symbol] = {
            "dates": d["dates"],
            "open": np.asarray(d["open"], dtype=float),
            "close": np.asarray(d["close"], dtype=float),
        }
    return out
