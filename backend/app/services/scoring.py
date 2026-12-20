"""Cross-sectional stock scoring for the Scanner leaderboard.

Each cached stock gets a composite score built from three standard factors,
computed from daily closes and standardized ACROSS the universe (z-scores), so a
score is relative: 100 ≈ average stock, higher = stronger than peers right now.

    score = 100 + 15 · (0.5·z(momentum) + 0.3·z(trend) + 0.2·z(quality))

Factors:
  momentum – blended 1m / 3m / 6m return
  trend    – price vs its 50- and 200-day moving averages
  quality  – return-to-volatility (Sharpe-like) over ~3 months

IMPORTANT: a high score means "strong recent momentum/trend versus peers" — NOT
"will go up." It's a ranking/research signal, not a prediction. Any "buy the top
N" idea must be backtested honestly (costs + slippage) before it's trusted.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..data import history
from ..models import Instrument

MIN_BARS = 150
_SCORE_CACHE: dict = {}
_CACHE_TTL = 300.0  # daily scores don't change intraday; recompute at most every 5 min

# Score classification (centered at 100, ~15 pts per std):
GOOD_SCORE = 120.0   # >= this = strong (buy-worthy)
EXIT_SCORE = 100.0   # < this = weak (auto-exit)

# "Recommended": very low promoter holding + strong institutional (FII+DII).
# Flags professionally-managed / institutionally-owned companies and gives them
# a score boost so they rank up.
REC_PROMOTER_MAX = 40.0   # promoter below this = "very less"
REC_INST_MIN = 25.0       # FII + DII combined at/above this = strong institutional
REC_BONUS = 15.0          # priority boost to the score


def verdict(score: float) -> str:
    if score >= GOOD_SCORE:
        return "good"
    if score < EXIT_SCORE:
        return "bad"
    return "neutral"


# Analyst-style rating words, best → worst. Order matters for filtering.
RATING_ORDER = ["Avoid", "Neutral", "Hold", "Buy", "Strong Buy"]


def rating(score: float, mode: str = "final") -> str:
    """Map a raw score to an analyst-style call. 'final' = the 0–100 Final score;
    'momentum' = the ~100-centered z-score model."""
    if mode == "momentum":
        if score >= 125:
            return "Strong Buy"
        if score >= 110:
            return "Buy"
        if score >= 100:
            return "Hold"
        if score >= 88:
            return "Neutral"
        return "Avoid"
    # Final score (0–100, un-normalized; ~80 is buy-grade).
    if score >= 78:
        return "Strong Buy"
    if score >= 64:
        return "Buy"
    if score >= 52:
        return "Hold"
    if score >= 40:
        return "Neutral"
    return "Avoid"


def _factors(close: np.ndarray) -> tuple[float, float, float] | None:
    n = len(close)

    def ret(k: int) -> float:
        return close[-1] / close[-1 - k] - 1.0 if n > k and close[-1 - k] > 0 else np.nan

    r1, r3, r6 = ret(21), ret(63), ret(126)
    momentum = np.nanmean([r1, r3, r6])

    sma50 = close[-50:].mean() if n >= 50 else np.nan
    sma200 = close[-200:].mean() if n >= 200 else np.nan
    t50 = close[-1] / sma50 - 1.0 if sma50 == sma50 and sma50 > 0 else np.nan
    t200 = close[-1] / sma200 - 1.0 if sma200 == sma200 and sma200 > 0 else np.nan
    trend = np.nanmean([t50, t200])

    window = close[-64:]
    rets = np.diff(window) / window[:-1] if len(window) >= 2 else np.array([])
    quality = float(rets.mean() / rets.std()) if rets.size and rets.std() > 0 else np.nan

    if np.isnan(momentum) or np.isnan(trend) or np.isnan(quality):
        return None
    return float(momentum), float(trend), float(quality)


#: A listing whose newest bar trails the market's newest bar by more than this
#: many calendar days is priced on old data (suspended, illiquid, or a broken
#: data feed — ~2k BSE names froze this way in Sep 2026).
STALE_DAYS = 7
STALE_VERDICT = "Stale price"


#: A one-day move outside this band is almost never a real trade on Indian
#: exchanges (5–20% circuit limits) — it's a split/bonus Yahoo never adjusted
#: for, or bad data. (updater.repair_corporate_actions fixes the ones Yahoo HAS
#: adjusted; this catches the rest.)
BREAK_LOW, BREAK_HIGH = 0.6, 1.7
BREAK_LOOKBACK = 260   # ~1 trading year: the window the indicators actually use
DATA_ISSUE_VERDICT = "Data issue"


def price_break(close, dates) -> str | None:
    """Date of the most recent circuit-breaking one-day move in the last
    BREAK_LOOKBACK bars, or None. Such a jump makes trend/momentum/stop-loss
    maths meaningless, so the row must not be trusted as a buy/sell signal."""
    n = len(close)
    for i in range(n - 1, max(0, n - BREAK_LOOKBACK), -1):
        prev = close[i - 1]
        if prev > 0:
            ratio = close[i] / prev
            if ratio < BREAK_LOW or ratio > BREAK_HIGH:
                return dates[i]
    return None


def mark_stale(rows: list[dict]) -> None:
    """Flag rows that can't be trusted, keeping their score for reference:
      • `last_date` trails the newest date among them by > STALE_DAYS → 'Stale price'
      • `price_break` set (unadjusted split / bad data in the last year) → 'Data issue'
    Either way ★ recommended is cleared, so autopaper never proposes a buy off a
    weeks-old close or a fake crash."""
    for r in rows:
        if r.get("price_break"):
            r["verdict"] = DATA_ISSUE_VERDICT
            r["recommended"] = False
    dates = [r["last_date"] for r in rows if r.get("last_date")]
    if not dates:
        return
    newest = datetime.fromisoformat(max(dates))
    for r in rows:
        d = r.get("last_date")
        if not d:
            continue
        lag = (newest - datetime.fromisoformat(d)).days
        r["stale_days"] = lag
        if lag > STALE_DAYS:
            r["verdict"] = STALE_VERDICT
            r["recommended"] = False


def _ge(v, t) -> bool:
    return v is not None and v >= t


def _pe_ok(pe, mx: float = 15.0) -> bool:
    return pe is not None and 0 < pe <= mx


def is_quality(r: dict) -> bool:
    """The one screen that beat NIFTY out-of-sample in backtesting: real
    profitability (ROE>=15), NO promoter pledge, and genuine ownership conviction
    (strong FII+DII, or a committed promoter). STRICT — missing data fails."""
    roe = r.get("roe")
    if roe is None or roe < 15:
        return False
    if r.get("pledge") != 0:
        return False
    inst = (r.get("fii") or 0) + (r.get("dii") or 0)
    return inst >= 10 or (r.get("promoter") or 0) >= 50


def passes_strategy(r: dict, strat: str) -> bool:
    """Named fundamental screens (all conditions must hold). Note: Strategy A's
    'executable order book' condition has no structured data source — not enforced
    here; verify manually from filings."""
    if strat == "A":  # balanced: FII>=10 AND DII>=10 AND promoter>=50 AND P/E<=15
        return (_ge(r["fii"], 10) and _ge(r["dii"], 10)
                and _ge(r["promoter"], 50) and _pe_ok(r["pe"]))
    if strat == "B":  # high promoter: promoter>=70 AND P/E<=15
        return _ge(r["promoter"], 70) and _pe_ok(r["pe"])
    if strat == "C":  # high institutional: FII>=30 AND DII>=20 AND P/E<=15
        return _ge(r["fii"], 30) and _ge(r["dii"], 20) and _pe_ok(r["pe"])
    return True


def _z(vals: np.ndarray) -> np.ndarray:
    sd = vals.std()
    return (vals - vals.mean()) / sd if sd > 0 else np.zeros_like(vals)


def _z_partial(vals: np.ndarray) -> np.ndarray:
    """z-score only the stocks that have data (NaN → neutral 0)."""
    out = np.zeros_like(vals)
    mask = ~np.isnan(vals)
    if mask.sum() > 1:
        g = vals[mask]
        sd = g.std()
        if sd > 0:
            out[mask] = (vals[mask] - g.mean()) / sd
    return out


def _score_universe(db: Session) -> list[dict]:
    """Score EVERY stock with data (no price / P-E / institutional filters),
    z-scored over the full universe. This is the heavy pass — run once, cached,
    and shared; compute_scores() filters this result in memory."""
    from . import screening
    pe_lut = screening.pe_map(db)
    growth_lut = screening.growth_map(db)
    sh_lut = screening.shareholding_map(db)
    pledge_lut = screening.pledge_map(db)
    fund_lut = screening.fundamentals_map(db)

    meta: dict[str, tuple] = {}
    for sym, tok, exch in db.execute(
        select(Instrument.symbol, Instrument.token, Instrument.exchange)
    ).all():
        cur = meta.get(sym)
        if cur is None or (exch == "NSE" and cur[1] != "NSE"):
            meta[sym] = (tok, exch)

    since = (datetime.now() - timedelta(days=450)).strftime("%Y-%m-%d")
    panel = history.load_price_data(db, since=since, exchanges=("NSE", "BSE"))
    raw: list[dict] = []
    for symbol, d in panel.items():
        close = np.asarray(d["close"], dtype=float)
        if len(close) < MIN_BARS or close[-1] <= 0:
            continue
        f = _factors(close)
        if f is None:
            continue
        tok, exch = meta.get(symbol, (None, None))
        promoter, fii, dii = sh_lut.get(symbol, (None, None, None))
        fd = fund_lut.get(symbol, {})
        raw.append({"symbol": symbol, "price": round(float(close[-1]), 2),
                    "last_date": d["dates"][-1], "price_break": price_break(close, d["dates"]),
                    "token": tok, "exchange": exch,
                    "mom": f[0], "trend": f[1], "qual": f[2], "pe": pe_lut.get(symbol),
                    "promoter": promoter, "fii": fii, "dii": dii,
                    "public": fd.get("public"), "others": fd.get("others"), "roe": fd.get("roe"),
                    "pledge": pledge_lut.get(symbol), "growth": growth_lut.get(symbol)})

    if not raw:
        return []

    zm = _z(np.array([r["mom"] for r in raw]))
    zt = _z(np.array([r["trend"] for r in raw]))
    zq = _z(np.array([r["qual"] for r in raw]))
    zg = _z_partial(np.array([r["growth"] if r["growth"] is not None else np.nan for r in raw]))

    out: list[dict] = []
    for i, r in enumerate(raw):
        composite = 0.35 * zm[i] + 0.2 * zt[i] + 0.15 * zq[i] + 0.3 * zg[i]
        score = 100 + 15 * composite
        promoter, fii, dii = r.get("promoter"), r.get("fii"), r.get("dii")
        pledge = r.get("pledge")
        inst_sum = (fii or 0) + (dii or 0)
        recommended = (promoter is not None and promoter < REC_PROMOTER_MAX
                       and inst_sum >= REC_INST_MIN and pledge == 0)
        if recommended:
            score += REC_BONUS
        score = round(score, 1)
        out.append({
            "symbol": r["symbol"], "price": r["price"], "token": r["token"],
            "exchange": r.get("exchange"), "score": score, "verdict": rating(score, "momentum"),
            "recommended": recommended,
            "momentum_pct": round(r["mom"] * 100, 1),
            "trend_pct": round(r["trend"] * 100, 1),
            "quality": round(r["qual"], 2),
            "pe": r.get("pe"), "fii": fii, "dii": dii,
            "promoter": promoter, "pledge": pledge,
            "public": r.get("public"), "others": r.get("others"), "roe": r.get("roe"),
            "last_date": r["last_date"], "price_break": r["price_break"],
        })
    mark_stale(out)
    out.sort(key=lambda x: -x["score"])
    for rank, r in enumerate(out, 1):
        r["rank"] = rank
    return out


def refresh_full_scores(db: Session) -> list[dict]:
    """Recompute the full universe and cache it (called by the background job)."""
    data = _score_universe(db)
    _SCORE_CACHE["__full__"] = (time.time(), data)
    return data


def _get_full(db: Session) -> list[dict]:
    hit = _SCORE_CACHE.get("__full__")
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return hit[1]
    return refresh_full_scores(db)


def _get_full_hybrid(db: Session) -> list[dict]:
    hit = _SCORE_CACHE.get("__hybrid__")
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return hit[1]
    from . import hybrid
    data = hybrid.score_universe(db)
    _SCORE_CACHE["__hybrid__"] = (time.time(), data)
    return data


def refresh_all(db: Session) -> None:
    """Background job: recompute both score models + cache them."""
    refresh_full_scores(db)
    try:
        from . import hybrid
        _SCORE_CACHE["__hybrid__"] = (time.time(), hybrid.score_universe(db))
    except Exception:  # noqa: BLE001
        pass


def compute_scores(
    db: Session,
    min_price: float | None = None,
    max_price: float | None = None,
    max_pe: float | None = None,
    min_inst: float | None = None,
    strategy: str | None = None,
    score_mode: str = "momentum",
    live: bool = False,
    quality_only: bool = False,
    query: str | None = None,
    tragent_view: bool = False,
) -> list[dict]:
    """Filter the pre-computed full universe (instant), then optionally overlay
    live LTP on just the matching subset. A search `query` finds a stock anywhere
    in the universe (by ticker OR company name) and bypasses the other filters."""
    full = _get_full_hybrid(db) if score_mode == "hybrid" else _get_full(db)
    use_pe = max_pe is not None and max_pe > 0
    use_inst = min_inst is not None and min_inst > 0
    strat = strategy if strategy in ("A", "B", "C") else None

    # Search: match the ticker OR the full company name anywhere in the
    # universe, ignoring the price/PE/rating filters so the stock is always
    # findable. Full names come from InstrumentMeta (Angel ships tickers only:
    # "Glittek Granites" is GLITTEKG).
    q = (query or "").strip().upper()
    names = company_names(db) if q else {}

    rows: list[dict] = []
    for r in full:
        if q:
            if q not in r["symbol"] and q not in names.get(r["symbol"], ""):
                continue
            rows.append(dict(r))
            continue
        p = r["price"]
        if min_price and p < min_price:
            continue
        if max_price and p > max_price:
            continue
        if quality_only and not is_quality(r):
            continue
        if use_pe and (r["pe"] is None or r["pe"] <= 0 or r["pe"] >= max_pe):
            continue
        if use_inst:
            fii, dii = r["fii"], r["dii"]
            if not ((fii is not None and fii >= min_inst) or (dii is not None and dii >= min_inst)):
                continue
        if strat and not passes_strategy(r, strat):
            continue
        rows.append(dict(r))

    if live and rows:
        from ..broker.angel import angel_client
        if angel_client.status().get("connected"):
            ex_toks: dict[str, list] = {}
            for r in rows:
                if r.get("token"):
                    ex_toks.setdefault(r["exchange"], []).append(r["token"])
            tok_ltp = angel_client.get_ltp_batch(ex_toks)
            for r in rows:
                lp = tok_ltp.get(r.get("token"))
                if lp and lp > 0:
                    r["price"] = round(lp, 2)
            if (min_price or max_price) and not q:
                rows = [r for r in rows
                        if (not min_price or r["price"] >= min_price)
                        and (not max_price or r["price"] <= max_price)]

    for rank, r in enumerate(rows, 1):
        r["rank"] = rank

    # Tragent's macro/sector overlay. Off by default; in shadow mode it only
    # annotates. `tragent_view=True` (the dedicated Tragent dashboard) force-
    # applies the tilt for presentation regardless of shadow/active — a read-only
    # view that never feeds autopaper. Wrapped because a research dependency must
    # never be able to break scoring, and the default path feeds paper trading.
    try:
        from . import tragent
        rows = tragent.apply(rows, score_mode=score_mode, force_apply=tragent_view)
    except Exception:  # noqa: BLE001
        pass

    if q:
        scored = {r["symbol"] for r in full}
        rows.extend(unscored_matches(db, q, names, scored))
        for r in rows:
            r["company_name"] = names.get(r["symbol"], "").title() or None
    return rows


# ── Search helpers ────────────────────────────────────────────────────

_NAMES: dict = {"map": {}, "at": 0.0}


def company_names(db: Session) -> dict[str, str]:
    """symbol -> UPPER full company name (InstrumentMeta), cached 10 minutes."""
    if time.time() - _NAMES["at"] < 600 and _NAMES["map"]:
        return _NAMES["map"]
    from ..models import InstrumentMeta

    _NAMES["map"] = {sym: nm.upper() for sym, nm in db.execute(
        select(InstrumentMeta.symbol, InstrumentMeta.company_name)
        .where(InstrumentMeta.company_name.isnot(None))).all()}
    _NAMES["at"] = time.time()
    return _NAMES["map"]


def unscored_matches(db: Session, q: str, names: dict, scored: set) -> list[dict]:
    """Search hits that exist but have no score, each saying WHY — so a search
    never silently comes back empty for a real stock:
      • too little history (new listing: the Final score needs ~210 bars),
      • listed but no price data fetched yet (the daily pass backfills it)."""
    from sqlalchemy import func, or_

    from ..models import Candle, InstrumentMeta

    name_syms = [sym for sym, nm in names.items() if q in nm]
    cands = db.execute(
        select(Instrument.symbol, Instrument.exchange, Instrument.token, Instrument.name)
        .where(Instrument.exchange.in_(("NSE", "BSE")),
               or_(Instrument.symbol.like(f"%{q}%"), Instrument.symbol.in_(name_syms)))
        .limit(25)).all()
    # One row per company: a BSE twin of an NSE listing isn't tracked separately
    # (the NSE listing is the one the cache follows), so don't show it as "no data".
    nse_names = {nm for _s, ex, _t, nm in cands if ex == "NSE"}
    scored_names = {nm for sym, _e, _t, nm in cands if sym in scored}
    out, seen = [], set()
    for sym, exch, tok, nm in cands:
        if sym in scored or sym in seen or nm in scored_names:
            continue
        if exch == "BSE" and nm in nse_names:
            continue
        seen.add(sym)
        n, first, last = db.execute(
            select(func.count(), func.min(Candle.date), func.max(Candle.date))
            .where(Candle.token == tok, Candle.exchange == exch)).one()
        price = None
        if n:
            price = db.scalar(select(Candle.close).where(
                Candle.token == tok, Candle.exchange == exch, Candle.date == last))
            reason = (f"New listing — {n} trading days since {first}; scores need ~210"
                      if n < 210 else f"Not scorable — {n} bars, last {last}")
            verdict = "New listing" if n < 210 else "Not scored"
        else:
            m = db.scalars(select(InstrumentMeta).where(
                InstrumentMeta.token == tok, InstrumentMeta.exchange == exch)).first()
            verdict = "No data yet"
            reason = ("Yahoo has no price data for this listing"
                      if m and m.history_status == "no_data"
                      else "Price history not fetched yet — the daily data pass backfills it")
        out.append({"symbol": sym, "exchange": exch, "token": tok,
                    "price": round(price, 2) if price else None,
                    "score": None, "verdict": verdict, "unscored_reason": reason,
                    "bars": n, "listed": first, "last_date": last, "recommended": False,
                    "rank": None})
    # Tragent's sector, for context only (no score → nothing to tilt).
    try:
        from . import tragent
        overlay = tragent.fetch_overlay()
        for r in out:
            r["tragent_sector"], r["tragent_sector_source"] = tragent.resolve_sector(r["symbol"], overlay)
    except Exception:  # noqa: BLE001
        pass
    return out
