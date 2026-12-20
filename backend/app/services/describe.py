"""Per-stock 'Description' view: what the company is, who owns it, what it does,
plus a price history series for a chart. Business summary/sector come from
yfinance's company info (cached a day); ownership + ratios from the scraped
fundamentals; the price series from our cached daily candles.
"""

from __future__ import annotations

import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Candle, Fundamentals, Instrument

_INFO_CACHE: dict[str, tuple[float, dict]] = {}
_INFO_TTL = 86400.0  # company profile barely changes — cache a day


def _yahoo_ticker(inst: Instrument) -> str:
    if inst.exchange == "NSE":
        return f"{inst.symbol.split('-')[0]}.NS"
    if inst.exchange == "US":
        return inst.symbol            # US tickers need no suffix
    return f"{inst.token}.BO"


def _company_info(inst: Instrument) -> dict:
    """Business summary / sector / industry / website / market-cap from yfinance.
    Best-effort (network) and cached; returns {} on failure."""
    key = f"{inst.exchange}:{inst.symbol}"
    hit = _INFO_CACHE.get(key)
    if hit and time.time() - hit[0] < _INFO_TTL:
        return hit[1]
    out: dict = {}
    try:
        import yfinance as yf
        info = yf.Ticker(_yahoo_ticker(inst)).get_info() or {}
        out = {
            "summary": info.get("longBusinessSummary"),
            "sector": info.get("sector"),
            "industry": info.get("industry"),
            "website": info.get("website"),
            "market_cap": info.get("marketCap"),
            "employees": info.get("fullTimeEmployees"),
            "hq": ", ".join(x for x in (info.get("city"), info.get("country")) if x) or None,
        }
    except Exception:  # noqa: BLE001
        out = {}
    _INFO_CACHE[key] = (time.time(), out)
    return out


def _resolve(db: Session, symbol: str) -> Instrument | None:
    symbol = (symbol or "").strip().upper()
    rows = db.scalars(select(Instrument).where(Instrument.symbol == symbol)).all()
    if not rows:
        return None
    for r in rows:  # prefer NSE listing
        if r.exchange == "NSE":
            return r
    return rows[0]


def describe(db: Session, symbol: str) -> dict:
    inst = _resolve(db, symbol)
    if inst is None:
        return {"ok": False, "error": f"{symbol} not found."}

    # Price history from cached candles.
    candles = db.execute(
        select(Candle.date, Candle.close).where(Candle.symbol == inst.symbol).order_by(Candle.date)
    ).all()
    series = [{"date": d, "close": round(float(c), 2)} for d, c in candles if c and c > 0]

    stats: dict = {}
    if series:
        closes = [p["close"] for p in series]
        cur = closes[-1]

        def ago(n: int) -> float | None:
            return closes[-1 - n] if len(closes) > n else None

        def ret(n: int) -> float | None:
            p = ago(n)
            return round((cur / p - 1.0) * 100, 1) if p and p > 0 else None

        win = closes[-252:] if len(closes) >= 252 else closes
        stats = {
            "current": cur,
            "high_52w": round(max(win), 2),
            "low_52w": round(min(win), 2),
            "ret_1m": ret(21), "ret_6m": ret(126), "ret_1y": ret(252),
            "from_high": round((cur / max(win) - 1.0) * 100, 1) if max(win) > 0 else None,
        }

    # Downsample the chart to keep the payload light (~200 points).
    step = max(1, len(series) // 200)
    chart = series[::step]
    if series and chart[-1] != series[-1]:
        chart.append(series[-1])

    f = db.scalars(
        select(Fundamentals).where(Fundamentals.symbol == inst.symbol)
    ).first()
    fundamentals = None
    if f is not None:
        fundamentals = {
            "pe": f.pe, "roe": f.roe, "roce": f.roce,
            "sales_growth": f.sales_growth, "profit_growth": f.profit_growth,
            "pledge": f.pledge,
            "promoter": f.promoter_pct, "fii": f.fii_pct, "dii": f.dii_pct,
            "public": f.public_pct, "others": f.others_pct,
        }

    return {
        "ok": True,
        "symbol": inst.symbol,
        "name": (f.name if f and f.name else inst.name) or inst.symbol.replace("-EQ", ""),
        "exchange": inst.exchange,
        "company": _company_info(inst),
        "stats": stats,
        "fundamentals": fundamentals,
        "chart": chart,
    }
