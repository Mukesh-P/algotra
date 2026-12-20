"""Hybrid multi-factor score (7 factors, 100 pts) inspired by Seykota (trend),
O'Neil/Darvas (momentum), Buffett (quality), Greenblatt (value), Lynch (growth),
Asness (multi-factor), Dalio (risk).

Technical factors (Trend, Momentum, Risk-vol) come from cached OHLCV. Growth uses
scraped sales/profit growth + P/E (PEG). Quality/Value need ROE/ROCE/D-E from
Screener (scraped separately); until present they're skipped and the score is
normalized over the factors that DO have data, so it's always a fair 0-100.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta

import numpy as np

_NIFTY_CACHE = {"ts": 0.0, "ret": {}, "market_ok": True}


def _ema(x: np.ndarray, span: int) -> np.ndarray:
    a = 2.0 / (span + 1.0)
    out = np.empty_like(x)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out


def _rsi(close: np.ndarray, n: int = 14) -> float:
    if len(close) < n + 1:
        return 50.0
    d = np.diff(close)
    up = np.clip(d, 0, None)
    dn = -np.clip(d, None, 0)
    ru, rd = up[:n].mean(), dn[:n].mean()
    for i in range(n, len(d)):
        ru = (ru * (n - 1) + up[i]) / n
        rd = (rd * (n - 1) + dn[i]) / n
    if rd == 0:
        return 100.0
    rs = ru / rd
    return float(100 - 100 / (1 + rs))


def _atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, n: int = 14) -> float:
    if len(close) < n + 1:
        return float("nan")
    tr = np.maximum(high[1:] - low[1:],
                    np.maximum(np.abs(high[1:] - close[:-1]), np.abs(low[1:] - close[:-1])))
    atr = tr[:n].mean()
    for i in range(n, len(tr)):
        atr = (atr * (n - 1) + tr[i]) / n
    return float(atr)


def _adx(high: np.ndarray, low: np.ndarray, close: np.ndarray, n: int = 14) -> float:
    if len(close) < 2 * n:
        return float("nan")
    up = high[1:] - high[:-1]
    dn = low[:-1] - low[1:]
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0)
    minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = np.maximum(high[1:] - low[1:],
                    np.maximum(np.abs(high[1:] - close[:-1]), np.abs(low[1:] - close[:-1])))

    def _smooth(v):
        s = np.zeros(len(v))
        s[n - 1] = v[:n].sum()
        for i in range(n, len(v)):
            s[i] = s[i - 1] - s[i - 1] / n + v[i]
        return s

    atr = _smooth(tr)
    pdi = 100 * np.divide(_smooth(plus_dm), atr, out=np.zeros_like(atr), where=atr != 0)
    mdi = 100 * np.divide(_smooth(minus_dm), atr, out=np.zeros_like(atr), where=atr != 0)
    dx = 100 * np.abs(pdi - mdi) / np.where((pdi + mdi) == 0, 1, pdi + mdi)
    adx = dx[2 * n - 1:].mean() if len(dx) >= 2 * n else dx[n:].mean()
    return float(adx)


def technical_factors(bars: dict) -> dict | None:
    """From OHLCV arrays → the price-based inputs the hybrid score needs."""
    close = np.asarray(bars["close"], dtype=float)
    high = np.asarray(bars["high"], dtype=float)
    low = np.asarray(bars["low"], dtype=float)
    vol = np.asarray(bars["volume"], dtype=float)
    if len(close) < 210 or close[-1] <= 0:
        return None

    ema20 = _ema(close, 20)
    ema50 = _ema(close, 50)
    ema200 = _ema(close, 200)
    price = close[-1]
    hi52 = close[-252:].max()
    vol20 = vol[-20:].mean() if len(vol) >= 20 else vol.mean()
    daily = np.diff(close[-64:]) / close[-64:-1]
    return {
        "price": price,
        "ema20": float(ema20[-1]),   # trend supports — used for the entry zone
        "ema50": float(ema50[-1]),
        "above_stack": price > ema50[-1] > ema200[-1],
        "ema50_rising": ema50[-1] > ema50[-6],
        "adx": _adx(high, low, close),
        "rsi": _rsi(close),
        "near_high": price >= 0.95 * hi52,
        "vol_spike": vol[-1] > 2 * vol20 if vol20 > 0 else False,
        "breakout": price >= close[-60:-1].max(),
        "atr_pct": (_atr(high, low, close) / price) if price > 0 else np.nan,
        "vol_annual": float(daily.std() * np.sqrt(252)) if daily.size else np.nan,
        "ret6m": (price / close[-126] - 1.0) if len(close) > 126 and close[-126] > 0 else np.nan,
        "ret5d": (price / close[-6] - 1.0) if len(close) > 6 and close[-6] > 0 else np.nan,
        "hi52": float(hi52),   # 52-week high — used as the exit/target anchor
        "below_ema50": price < ema50[-1],  # exit signal
    }


def eps_cagr_pct(eps_start: float | None, eps_end: float | None,
                 years: int = 2) -> float | None:
    """FY27→FY29 EPS CAGR as a *percentage number* (e.g. 20.0 for 20%).

    years=2 spans FY27→FY29 (two compounding periods). Returns None if either
    EPS is missing or the base is non-positive (a CAGR off a zero/negative base
    is meaningless), and None on a negative end (loss) since PEG is undefined there.
    """
    if eps_start is None or eps_end is None or eps_start <= 0 or eps_end <= 0 or years <= 0:
        return None
    return ((eps_end / eps_start) ** (1.0 / years) - 1.0) * 100.0


def peg_forward(fy27_pe: float | None, eps_cagr_percent: float | None) -> float | None:
    """Forward PEG =  FY27 P/E  ÷  FY27–29 EPS CAGR (%).

    The growth rate is a percentage *number* (Lynch convention): a FY27 P/E of 30
    over a 20% EPS CAGR gives PEG = 30 / 20 = 1.5. Returns None unless both inputs
    are present and the growth rate is positive (PEG is undefined for flat/negative
    growth). Lower is cheaper for the growth; < 1 is the classic "cheap" line.
    """
    if fy27_pe is None or eps_cagr_percent is None or eps_cagr_percent <= 0 or fy27_pe <= 0:
        return None
    return fy27_pe / eps_cagr_percent


def entry_zone(tf: dict, verdict: str = "") -> dict:
    """WHERE to buy and WHERE to exit — entry/exit discipline so you are not
    chasing an already extended price (the "it says buy when it's already high"
    problem). Anchored to the rising 20/50-day EMA (trend support), with an
    ATR-aware stop (exit-on-loss), a target (exit-on-gain), the resulting
    risk/reward, and an anti-chase flag. Risk management, not a predictor — a
    strong stock may simply never pull back.

    Implements the buildable parts of edits.txt §27-34 (EPS / ATR-extension /
    anti-chase / R:R) on data Algotra already has. The news/rumour/social scores
    (§14-24, 35-39) need external feeds Algotra doesn't collect — not built.

    Fields (None if EMAs/ATR unavailable):
      buy_price     — pay no more than this (~3% above the 20-EMA); above it you're chasing
      ideal_buy     — the sweet-spot pullback entry (the 20-EMA itself)
      target_price  — exit-on-gain: the 52-week high, or +3 ATR, whichever is higher
      stop_price    — exit-on-loss: below the 50-EMA / 2 ATR under price
      rrr           — reward:risk at the current price = (target−price)/(price−stop)
      extended_pct  — how far (%) price sits above the 20-EMA
      extension_atr — (price−EMA20)/ATR  (edits.txt §28 "ATR extension")
      in_buy_zone   — price ≤ buy_price
      anti_chase    — too extended to enter (>3 ATR above trend, or >10% over buy_price)
      buy_ready     — good rating + in the zone + uptrend + not chasing → buy now
      entry_action  — human-readable verdict
    """
    price = float(tf.get("price") or 0.0)
    ema20 = tf.get("ema20")
    ema50 = tf.get("ema50")
    atr = float(tf.get("atr_pct") or 0.0) * price
    hi52 = tf.get("hi52")
    if not ema20 or not ema50 or price <= 0 or atr <= 0:
        return {"buy_price": None, "ideal_buy": None, "target_price": None,
                "stop_price": None, "rrr": None, "extended_pct": None,
                "extension_atr": None, "in_buy_zone": False, "anti_chase": False,
                "buy_ready": False, "entry_action": None}
    ext = (price / ema20 - 1.0) * 100.0
    extension_atr = round((price - ema20) / atr, 2)          # §28
    buy_price = round(ema20 * 1.03, 2)                       # ≤3% over 20-EMA = not chasing
    ideal_buy = round(float(ema20), 2)                       # pullback sweet spot
    stop_price = round(min(ema50 * 0.97, price - 2.0 * atr), 2)     # exit-on-loss
    target_price = round(max(float(hi52 or 0.0), price + 3.0 * atr), 2)  # exit-on-gain
    risk = price - stop_price
    rrr = round((target_price - price) / risk, 2) if risk > 0 else None
    uptrend = bool(tf.get("above_stack")) or price > ema50
    in_zone = price <= buy_price
    anti_chase = bool(extension_atr > 3.0 or price > buy_price * 1.10)   # §34
    buy_ready = bool(verdict in ("Strong Buy", "Buy") and in_zone
                     and uptrend and not anti_chase)
    if anti_chase:
        action = (f"don't chase — {extension_atr:g}× ATR above trend; "
                  f"wait for ~₹{ideal_buy:g}")
    elif in_zone:
        action = "in buy zone"
    else:
        action = f"extended {ext:.0f}% above trend — wait for a pullback to ~₹{ideal_buy:g}"
    return {"buy_price": buy_price, "ideal_buy": ideal_buy,
            "target_price": target_price, "stop_price": stop_price, "rrr": rrr,
            "extended_pct": round(ext, 1), "extension_atr": extension_atr,
            "in_buy_zone": in_zone, "anti_chase": anti_chase,
            "buy_ready": buy_ready, "entry_action": action}


def score_stock(tf: dict, rs_rank: float, beta: float | None,
                fund: dict) -> dict:
    """THE FINAL COMBINED SCORE — every formula given so far, unified into one
    100-pt model. Blends the legends' 7-factor hybrid (Seykota trend, O'Neil
    momentum, Buffett quality, Greenblatt value, Lynch growth, Dalio risk, Simons
    RS-rank) WITH the ownership screens (★ recommended: low-promoter+strong-FII/DII
    +zero-pledge; and Strategy A/B/C promoter/institutional theses) folded into a
    dedicated Ownership factor, plus the P/E<=15 value gate.

    Weights (sum 100): Trend 20 · Momentum 15 · Quality 15 · Ownership 15 ·
    Value 10 · Growth 10 · Risk 10 · RS-rank 5.

    Un-normalized: a missing factor earns 0, so a stock can't top the board on
    technicals alone — reaching the ~80 buy threshold needs the fundamentals AND
    ownership data present and strong."""
    earned = 0.0
    possible = 0.0
    parts: dict[str, float] = {}

    # 1 — Trend (20): Seykota — ride the trend, only longs above the stack.
    t = 0.0
    t += 7 if tf["above_stack"] else 0          # price > 50EMA > 200EMA
    t += 5 if tf["ema50_rising"] else 0
    if not np.isnan(tf["adx"]):
        t += 4 if tf["adx"] > 25 else 0         # real trend, not chop
    t += 4 if rs_rank >= 80 else 0              # top-quintile relative strength
    parts["trend"] = t
    earned += t
    possible += 20

    # 2 — Momentum (15): O'Neil / Darvas — buy strength near highs on volume.
    m = 0.0
    m += 5 if tf["near_high"] else 0
    m += 4 if tf["vol_spike"] else 0
    m += 3 if tf["breakout"] else 0
    m += 3 if 60 <= tf["rsi"] <= 75 else 0
    parts["momentum"] = m
    earned += m
    possible += 15

    # 3 — RS-rank (5): Simons — cross-sectional statistical rank, scaled continuously.
    rr = round(5.0 * max(0.0, min(rs_rank, 100.0)) / 100.0, 1)
    parts["rs"] = rr
    earned += rr
    possible += 5

    # 4 — Risk (10): Dalio — prefer calm, low-beta names (sizing is portfolio-level).
    rk = 0.0
    risk_possible = 0.0
    if beta is not None and not np.isnan(beta):
        rk += 6 if beta < 1.2 else 0
        risk_possible += 6
    if not np.isnan(tf["atr_pct"]):
        rk += 4 if tf["atr_pct"] < 0.04 else 0
        risk_possible += 4
    if risk_possible:
        parts["risk"] = rk
        earned += rk
        possible += risk_possible

    sg, pg, pe = fund.get("sales_growth"), fund.get("profit_growth"), fund.get("pe")
    roe, de, roce = fund.get("roe"), fund.get("de"), fund.get("roce")
    # PEG — prefer the forward definition (FY27 P/E ÷ FY27–29 EPS CAGR %) when
    # forward estimates are supplied, else fall back to the trailing proxy
    # (trailing P/E ÷ 3yr profit growth). No forward-estimate source is wired in
    # yet, so today every stock takes the trailing branch and behaviour is
    # unchanged; the forward path lights up the moment `fy27_pe` and the FY27–29
    # EPS estimates are populated on the fundamentals row.
    eps_cagr = fund.get("eps_cagr_27_29")
    if eps_cagr is None:
        eps_cagr = eps_cagr_pct(fund.get("eps_fy27"), fund.get("eps_fy29"), years=2)
    peg = peg_forward(fund.get("fy27_pe"), eps_cagr)
    if peg is None:
        peg = (pe / pg) if (pe and pg and pg > 0) else None

    # 5 — Quality (15): Buffett — high ROE, low leverage, growing earnings.
    if roe is not None or de is not None:
        q = 0.0
        q += 8 if (roe is not None and roe > 20) else (4 if (roe is not None and roe > 12) else 0)
        q += 4 if (de is not None and de < 0.5) else 0
        q += 3 if (pg is not None and pg > 0) else 0
        parts["quality"] = q
        earned += q
        possible += 15

    # 6 — Value (10): Greenblatt "magic formula" + the P/E<=15 gate you asked for.
    if pe is not None or roce is not None:
        v = 0.0
        v += 4 if (pe is not None and 0 < pe <= 15) else 0   # P/E<=15 rule
        v += 3 if (roce is not None and roce > 20) else 0    # high return on capital
        v += 3 if (peg is not None and peg < 1.5) else 0     # not overpaying for growth
        parts["value"] = v
        earned += v
        possible += 10

    # 7 — Growth (10): Lynch — sales & earnings growth, reasonable PEG.
    if sg is not None or pg is not None:
        g = 0.0
        g += 4 if (sg is not None and sg > 15) else 0
        g += 3 if (pg is not None and pg > 20) else 0
        g += 3 if (peg is not None and peg < 1.5) else 0
        parts["growth"] = g
        earned += g
        possible += 10

    # 8 — Ownership (15): YOUR ownership formulas unified —
    #   • pledge == 0            (hard safety flag from the ★ recommended rule)
    #   • FII>=10 OR DII>=10     (institutional presence; your min-inst filter)
    #   • promoter>=50 OR FII+DII>=25  (conviction: committed promoter [Strat B]
    #                                   OR strong institutional [Strat C / ★ rec])
    prom, fii, dii = fund.get("promoter"), fund.get("fii"), fund.get("dii")
    pledge = fund.get("pledge")
    if prom is not None or fii is not None or dii is not None or pledge is not None:
        o = 0.0
        inst_sum = (fii or 0) + (dii or 0)
        o += 4 if pledge == 0 else 0
        o += 4 if ((fii is not None and fii >= 10) or (dii is not None and dii >= 10)) else 0
        o += 7 if ((prom is not None and prom >= 50) or inst_sum >= 25) else 0
        parts["ownership"] = o
        earned += o
        possible += 15

    # ★ Recommended flag (unchanged thesis): low promoter + strong FII/DII + no pledge.
    inst_sum = (fii or 0) + (dii or 0)
    recommended = (prom is not None and prom < 40 and inst_sum >= 25 and pledge == 0)

    score = round(earned, 1)
    return {"hybrid_score": score, "parts": parts, "recommended": recommended,
            "peg": round(peg, 2) if peg is not None else None,  # forward if estimates present, else trailing
            "coverage": round(possible / 100.0, 2)}  # fraction of framework with data


def market_ok() -> bool:
    """True when NIFTY is above its 200-EMA (Dalio-style regime gate). Used to
    block new long entries in a downtrending market. Cached 1h via _nifty_data."""
    try:
        return bool(_nifty_data()[1])
    except Exception:  # noqa: BLE001
        return True  # fail-open: don't block trading if the check errors


def _nifty_data() -> tuple[dict, bool]:
    """NIFTY daily returns {date: ret} + whether NIFTY > its 200-EMA (market
    filter). Cached 1h."""
    if time.time() - _NIFTY_CACHE["ts"] < 3600 and _NIFTY_CACHE["ret"]:
        return _NIFTY_CACHE["ret"], _NIFTY_CACHE["market_ok"]
    try:
        import pandas as pd
        import yfinance as yf
        df = yf.download("^NSEI", period="3y", interval="1d", progress=False, auto_adjust=True)
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        close = np.asarray(df["Close"], dtype=float).ravel()
        dates = [str(d.date()) for d in df.index]
        ret = {dates[i]: close[i] / close[i - 1] - 1.0
               for i in range(1, len(close)) if close[i - 1] > 0}
        market_ok = bool(close[-1] > _ema(close, 200)[-1])
        _NIFTY_CACHE.update(ts=time.time(), ret=ret, market_ok=market_ok)
        return ret, market_ok
    except Exception:
        return _NIFTY_CACHE["ret"], _NIFTY_CACHE["market_ok"]


def _beta(bars: dict, nifty_ret: dict) -> float | None:
    close, dates = bars["close"], bars["dates"]
    if len(close) < 60 or not nifty_ret:
        return None
    sr, nr = [], []
    for i in range(max(1, len(close) - 250), len(close)):
        d = dates[i]
        if close[i - 1] > 0 and d in nifty_ret:
            sr.append(close[i] / close[i - 1] - 1.0)
            nr.append(nifty_ret[d])
    if len(sr) < 30:
        return None
    sr_a, nr_a = np.array(sr), np.array(nr)
    var = nr_a.var()
    return float(np.cov(sr_a, nr_a)[0, 1] / var) if var > 0 else None


def score_universe(db) -> list[dict]:
    """Hybrid-score every stock. Returns scanner-compatible rows ranked by the
    100-pt hybrid score (RS-rank + beta computed across the universe)."""
    from sqlalchemy import select

    from ..data import history
    from ..models import Instrument
    from . import scoring, screening

    since = (datetime.now() - timedelta(days=650)).strftime("%Y-%m-%d")
    panel = history.load_ohlcv(db, since=since, exchanges=("NSE", "BSE"))
    fund = screening.fundamentals_map(db)
    meta: dict[str, tuple] = {}
    for sym, tok, exch in db.execute(
        select(Instrument.symbol, Instrument.token, Instrument.exchange)
    ).all():
        cur = meta.get(sym)
        if cur is None or (exch == "NSE" and cur[1] != "NSE"):
            meta[sym] = (tok, exch)
    nifty_ret, _market_ok = _nifty_data()

    tmp = []
    for sym, bars in panel.items():
        tf = technical_factors(bars)
        if tf is None:
            continue
        tmp.append((sym, tf, _beta(bars, nifty_ret)))
    if not tmp:
        return []

    r6 = np.array([t[1]["ret6m"] if not np.isnan(t[1]["ret6m"]) else -1e9 for t in tmp])
    rs = np.empty(len(r6))
    rs[r6.argsort()] = np.linspace(0, 100, len(r6))

    out = []
    for i, (sym, tf, beta) in enumerate(tmp):
        f = fund.get(sym, {})
        sc = score_stock(tf, rs[i], beta, f)
        s = sc["hybrid_score"]
        tok, exch = meta.get(sym, (None, None))
        verdict = scoring.rating(s, "final")
        row = {
            "symbol": sym, "price": round(tf["price"], 2), "token": tok, "exchange": exch,
            "score": s, "verdict": verdict,
            "recommended": sc["recommended"], "hybrid_coverage": sc["coverage"],
            "momentum_pct": round(tf["ret6m"] * 100, 1) if not np.isnan(tf["ret6m"]) else None,
            "trend_pct": round(float(rs[i]), 0),   # RS rank
            "quality": round(tf["adx"], 0) if not np.isnan(tf["adx"]) else None,  # ADX
            "pe": f.get("pe"), "fii": f.get("fii"), "dii": f.get("dii"),
            "promoter": f.get("promoter"), "pledge": f.get("pledge"),
            "public": f.get("public"), "others": f.get("others"), "roe": f.get("roe"),
            "adx": round(tf["adx"], 1) if not np.isnan(tf["adx"]) else None,
            "below_ema50": bool(tf["below_ema50"]),  # trend-break exit signal
            "last_date": panel[sym]["dates"][-1],
            "price_break": scoring.price_break(panel[sym]["close"], panel[sym]["dates"]),
        }
        row.update(entry_zone(tf, verdict))   # WHERE to buy (entry discipline)
        out.append(row)
    scoring.mark_stale(out)
    out.sort(key=lambda x: -x["score"])
    for rank, r in enumerate(out, 1):
        r["rank"] = rank
    return out
