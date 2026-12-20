"""Pre-Breakout (Coiled Spring) score — a LEADING/anticipatory screen, the
opposite of the lagging Final/Momentum scores. Instead of rewarding stocks that
already broke out (near_high + breakout + vol_spike), it rewards stocks that are
going QUIET inside an uptrend — volatility contracting, volume drying up, price
tightening under resistance — the setup that OFTEN precedes a move.

Built entirely from the FORMULAS.md indicators (EMA, RSI, ATR-style volatility,
RS-rank). Scored 0–100, cross-sectional RS across the NSE+BSE universe.

⚠️ HONEST: low volatility precedes HIGH volatility, not necessarily UP. Roughly
half of coils break down. This is a pre-open WATCHLIST of setups, not a promise
of a +5–10% move — the real hit-rate must be measured by backtest.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta

import numpy as np

from . import hybrid

_CACHE: dict = {"ts": 0.0, "data": None}
_TTL = 600.0  # daily data — recompute at most every 10 min
MIN_TURNOVER = 2_500_000.0  # ₹25 lakh median daily turnover — filters frozen/illiquid names


def _label(score: float) -> str:
    # Calibrated so "Primed" is the rare, genuinely-tight top slice (~top 1–2%).
    if score >= 80:
        return "Primed"
    if score >= 66:
        return "Coiling"
    if score >= 50:
        return "Building"
    return "Flat"


def _grade(x: float, thresholds: list, points: list) -> float:
    """Graded partial credit: lower x = tighter = more points. Returns the points
    for the first threshold x clears; 0 if it clears none. (Spreads scores out so
    they don't clump at round numbers.)"""
    for t, p in zip(thresholds, points):
        if x <= t:
            return p
    return 0.0


def _score_one(close, high, low, vol, rs_rank) -> tuple[float, dict]:
    n = len(close)
    price = float(close[-1])
    ema50 = hybrid._ema(close, 50)
    ema200 = hybrid._ema(close, 200)
    ret = np.diff(close) / close[:-1]
    hi52 = close[-252:].max() if n >= 252 else close.max()
    hi20 = high[-20:].max()
    rsi = hybrid._rsi(close)
    rng7 = (high[-7:].max() - low[-7:].min()) / price if price > 0 else 1.0
    vol5, vol20 = vol[-5:].mean(), vol[-20:].mean()

    # ── The COIL (dominant, 63 pts) — graded so only genuine tightness scores high ──
    coil = 0.0
    # returns-volatility contraction (22): σ of last 10d vs last 50d
    if len(ret) >= 50 and ret[-50:].std() > 0:
        coil += _grade(ret[-10:].std() / ret[-50:].std(), [0.35, 0.5, 0.65, 0.8], [22, 15, 8, 3])
    # 20d-vs-60d range compression (10)
    if n >= 60:
        r20 = (high[-20:].max() - low[-20:].min()) / price
        r60 = (high[-60:].max() - low[-60:].min()) / price
        if r60 > 0:
            coil += _grade(r20 / r60, [0.40, 0.55, 0.70], [10, 6, 3])
    # tight 7-day range (13)
    coil += _grade(rng7, [0.04, 0.06, 0.08], [13, 8, 4])
    # coiling just under resistance (10) — must NOT be extended above the 20d high
    if price <= hi20 * 1.02:
        coil += _grade((hi20 - price) / hi20 if hi20 > 0 else 1, [0.03, 0.06, 0.10], [10, 6, 2])
    # RSI in the reset zone (8) — room to run, not overbought
    coil += 8 if 45 <= rsi <= 58 else (3 if 40 <= rsi <= 63 else 0)

    # ── Volume dry-up + nudge (12) ──
    volp = 0.0
    if vol20 > 0:
        volp += _grade(vol5 / vol20, [0.5, 0.7, 0.9], [7, 4, 1])
    volp += 5 if (close[-1] > close[-2] and vol[-1] > vol5) else 0

    # ── Context (25): trend must be intact + decent relative strength ──
    ctx = 0.0
    ctx += 9 if price > ema200[-1] else 0
    ctx += 4 if ema50[-1] > ema50[-10] else 0
    ctx += 2 if price >= 0.80 * hi52 else 0
    ctx += _grade(-rs_rank, [-80, -60, -45], [10, 6, 3])  # RS-rank ≥80→10, ≥60→6, ≥45→3

    total = round(coil + volp + ctx, 1)
    info = {
        "rsi": round(float(rsi), 0),
        "dist_high_pct": round((price / hi20 - 1) * 100, 1) if hi20 > 0 else None,
        "range7_pct": round(rng7 * 100, 1),
        "vol_ratio": round(float(vol5 / vol20), 2) if vol20 > 0 else None,
        "contracting": bool(coil >= 30),
    }
    return total, info


def score_prebreakout(db) -> list[dict]:
    from sqlalchemy import select

    from ..data import history
    from ..models import Instrument

    since = (datetime.now() - timedelta(days=420)).strftime("%Y-%m-%d")
    panel = history.load_ohlcv(db, since=since, exchanges=("NSE", "BSE"))
    meta: dict = {}
    for sym, tok, exch in db.execute(
        select(Instrument.symbol, Instrument.token, Instrument.exchange)
    ).all():
        cur = meta.get(sym)
        if cur is None or (exch == "NSE" and cur[1] != "NSE"):
            meta[sym] = (tok, exch)

    tmp = []
    for sym, bars in panel.items():
        close = bars["close"]
        if len(close) < 210 or close[-1] <= 0:
            continue
        # Liquidity floor: skip frozen/illiquid names (a 0%-range, no-volume stock
        # isn't "coiled", it's just not trading — those falsely score as maximally
        # contracted). Require ≥₹25 lakh median daily turnover over 20 sessions.
        turn = float(np.median(close[-20:] * bars["volume"][-20:]))
        if turn < MIN_TURNOVER:
            continue
        ret3 = close[-1] / close[-63] - 1 if len(close) > 63 and close[-63] > 0 else -9
        tmp.append((sym, bars, ret3))
    if not tmp:
        return []

    r3 = np.array([t[2] for t in tmp])
    rs = np.empty(len(r3))
    rs[r3.argsort()] = np.linspace(0, 100, len(r3))

    out = []
    for i, (sym, bars, _r3) in enumerate(tmp):
        s, info = _score_one(bars["close"], bars["high"], bars["low"], bars["volume"], rs[i])
        tok, exch = meta.get(sym, (None, None))
        out.append({
            "symbol": sym, "price": round(float(bars["close"][-1]), 2), "token": tok,
            "exchange": exch, "score": s, "setup": _label(s),
            "rs_rank": round(float(rs[i]), 0), **info,
        })
    out.sort(key=lambda x: -x["score"])
    for rank, r in enumerate(out, 1):
        r["rank"] = rank
    return out


def refresh_prebreakout(db) -> None:
    """Compute + cache. Called by the background warmer thread (never in a request
    path — the full-universe scan is too heavy to run synchronously)."""
    _CACHE.update(ts=time.time(), data=score_prebreakout(db))


def maybe_refresh(db) -> None:
    """Recompute only when the cache is empty or past its TTL (bounds the cost)."""
    if _CACHE["data"] is None or time.time() - _CACHE["ts"] > _TTL:
        refresh_prebreakout(db)


def get_prebreakout() -> list[dict]:
    """Serve from cache instantly; [] until the warmer has run once."""
    return _CACHE["data"] or []
