"""Scoring for the GLOBAL (US) dashboard. No fundamentals available, so this is a
purely TECHNICAL model, normalized to 0–100 (unlike the Indian Final score which
folds in ownership/quality). Uses the S&P 500 as the market-regime benchmark.

    Trend 40 · Momentum 30 · RS-rank 15 · Risk 15  = 100
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta

import numpy as np

from . import hybrid, scoring

_CACHE: dict = {"ts": 0.0, "data": None}
_TTL = 300.0
_SP_CACHE = {"ts": 0.0, "ret": {}, "market_ok": True}


def _sp500() -> tuple[dict, bool]:
    """S&P 500 daily returns + whether it's above its 200-EMA. Cached 1h."""
    if time.time() - _SP_CACHE["ts"] < 3600 and _SP_CACHE["ret"]:
        return _SP_CACHE["ret"], _SP_CACHE["market_ok"]
    try:
        import pandas as pd
        import yfinance as yf
        df = yf.download("^GSPC", period="3y", interval="1d", progress=False, auto_adjust=True)
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        close = np.asarray(df["Close"], dtype=float).ravel()
        dates = [str(d.date()) for d in df.index]
        ret = {dates[i]: close[i] / close[i - 1] - 1.0
               for i in range(1, len(close)) if close[i - 1] > 0}
        market_ok = bool(close[-1] > hybrid._ema(close, 200)[-1])
        _SP_CACHE.update(ts=time.time(), ret=ret, market_ok=market_ok)
        return ret, market_ok
    except Exception:  # noqa: BLE001
        return _SP_CACHE["ret"], _SP_CACHE["market_ok"]


def _score(tf: dict, rs_rank: float, beta: float | None) -> float:
    # Trend (40)
    t = (15 if tf["above_stack"] else 0) + (10 if tf["ema50_rising"] else 0)
    t += 8 if (not np.isnan(tf["adx"]) and tf["adx"] > 25) else 0
    t += 7 if rs_rank >= 80 else 0
    # Momentum (30)
    m = (10 if tf["near_high"] else 0) + (8 if tf["vol_spike"] else 0)
    m += 6 if tf["breakout"] else 0
    m += 6 if 60 <= tf["rsi"] <= 75 else 0
    # RS-rank (15)
    r = 15.0 * max(0.0, min(rs_rank, 100.0)) / 100.0
    # Risk (15)
    k = 0.0
    if beta is not None and not np.isnan(beta):
        k += 9 if beta < 1.2 else 0
    if not np.isnan(tf["atr_pct"]):
        k += 6 if tf["atr_pct"] < 0.04 else 0
    return round(t + m + r + k, 1)


def score_global(db) -> dict:
    from ..data import global_universe, history

    groups = global_universe.ticker_group()
    since = (datetime.now() - timedelta(days=650)).strftime("%Y-%m-%d")
    panel = history.load_ohlcv(db, since=since, exchanges=("US",))
    sp_ret, market_ok = _sp500()

    tmp = []
    for sym, bars in panel.items():
        tf = hybrid.technical_factors(bars)
        if tf is None:
            continue
        tmp.append((sym, tf, hybrid._beta(bars, sp_ret)))
    if not tmp:
        return {"market_ok": market_ok, "rows": []}

    r6 = np.array([t[1]["ret6m"] if not np.isnan(t[1]["ret6m"]) else -1e9 for t in tmp])
    rs = np.empty(len(r6))
    rs[r6.argsort()] = np.linspace(0, 100, len(r6))

    rows = []
    for i, (sym, tf, beta) in enumerate(tmp):
        s = _score(tf, rs[i], beta)
        rows.append({
            "symbol": sym, "group": groups.get(sym, "—"), "price": round(tf["price"], 2),
            "exchange": "US", "score": s, "verdict": scoring.rating(s, "final"),
            "ret6m_pct": round(tf["ret6m"] * 100, 1) if not np.isnan(tf["ret6m"]) else None,
            "rs_rank": round(float(rs[i]), 0),
            "adx": round(tf["adx"], 0) if not np.isnan(tf["adx"]) else None,
            "beta": round(beta, 2) if beta is not None and not np.isnan(beta) else None,
        })
    rows.sort(key=lambda x: -x["score"])
    for rank, r in enumerate(rows, 1):
        r["rank"] = rank
    return {"market_ok": market_ok, "rows": rows}


def get_global(db) -> dict:
    if _CACHE["data"] is not None and time.time() - _CACHE["ts"] < _TTL:
        return _CACHE["data"]
    data = score_global(db)
    _CACHE.update(ts=time.time(), data=data)
    return data
