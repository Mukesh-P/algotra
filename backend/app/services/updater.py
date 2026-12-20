"""Incremental daily-candle updater. Keeps the OHLCV cache current by fetching
only the recent bars (last ~month) for every cached symbol and appending the new
days. Runs on startup (if stale) and once a day; scores then reflect fresh data.

Cheap vs the 12-yr bulk build: only a short window per ticker, batched.
"""

from __future__ import annotations

import threading
import time
from datetime import date, datetime, timedelta

import pandas as pd
import yfinance as yf
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from ..models import Candle, InstrumentMeta

# Coarse module-level status so the UI can show progress / last refresh.
#: Seconds per ticker of a full update, measured 2026-10-27 (547 s / 5,687
#: tickers). Seeds the time-remaining estimate until a run measures its own.
DEFAULT_SECONDS_PER_TICKER = 0.096

STATUS: dict = {"updating": False, "last_run": None, "added": 0, "last_date": None,
                # progress for the time-remaining estimate
                "started_at": None, "dl_started_at": None, "total": 0, "done": 0, "pct": 0.0,
                "seconds_per_ticker": DEFAULT_SECONDS_PER_TICKER,
                "message": "idle"}
_lock = threading.Lock()


def _yahoo(symbol: str, exchange: str, token: str) -> str:
    if exchange == "NSE":
        return f"{symbol.split('-')[0]}.NS"
    if exchange == "US":
        return symbol
    return f"{token}.BO"


def _candidates(symbol: str, exchange: str, token: str, known: str | None = None) -> list[str]:
    """Yahoo tickers to try, best first. The one that last worked (remembered in
    InstrumentMeta) leads. BSE needs a fallback: Yahoo stopped serving many
    numeric scrip codes ('513528.BO' → empty) while still serving the symbol
    form ('GLITTEKG.BO') — which silently froze ~2k BSE stocks in Sep 2026."""
    out = [known] if known else []
    out.append(_yahoo(symbol, exchange, token))
    if exchange == "BSE":
        out.append(f"{symbol.split('-')[0]}.BO")
    seen: set = set()
    return [t for t in out if t and not (t in seen or seen.add(t))]


def _period_for(days_behind: int) -> str:
    """Smallest yfinance window that covers a gap of `days_behind` calendar days."""
    if days_behind <= 25:
        return "1mo"
    if days_behind <= 85:
        return "3mo"
    if days_behind <= 175:
        return "6mo"
    if days_behind <= 360:
        return "1y"
    return "5y"


#: Pause between Yahoo batches — it rate-limits bursts ("Too Many Requests"),
#: and a rate-limited batch just comes back empty.
BATCH_PAUSE_SECONDS = 1.5


def _download(tickers: list[str], period: str, chunk: int = 120) -> dict:
    """ticker -> non-empty OHLCV frame, for whichever tickers Yahoo answered."""
    got: dict = {}
    for n, group in enumerate(_chunks(tickers, chunk)):
        if n:
            time.sleep(BATCH_PAUSE_SECONDS)
        try:
            data = yf.download(group, period=period, interval="1d", group_by="ticker",
                               auto_adjust=True, progress=False, threads=True)
        except Exception:  # noqa: BLE001
            continue
        finally:
            if STATUS["updating"]:
                STATUS["done"] += len(group)
        single = len(group) == 1
        for tk in group:
            try:
                df = data if single else data[tk]
            except Exception:
                continue
            if df is None or df.empty:
                continue
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df = df.dropna()
            if not df.empty:
                got[tk] = df
    return got


def fetch_with_fallback(items: dict, period: str, chunk: int = 120) -> dict:
    """items: key -> candidate tickers. Tries each key's first candidate in bulk,
    then the next candidate only for keys still empty, and so on.
    Returns key -> (ticker that worked, frame)."""
    found: dict = {}
    depth = max((len(c) for c in items.values()), default=0)
    for level in range(depth):
        want = {k: c[level] for k, c in items.items() if k not in found and len(c) > level}
        if not want:
            break
        if level and STATUS["updating"]:
            STATUS["total"] += len(set(want.values()))   # fallback tickers = extra work
        frames = _download(sorted(set(want.values())), period, chunk)
        for k, tk in want.items():
            if tk in frames:
                found[k] = (tk, frames[tk])
    return found


def _unfinished_day(exchange: str) -> str | None:
    """Today's date while today's Indian session hasn't closed (before 15:45 IST
    on a weekday). Yahoo returns a live, half-formed bar for today during market
    hours; since the updater never revisits a date it already has, saving it
    would freeze an intraday price in place of the real close."""
    if exchange not in ("NSE", "BSE"):
        return None
    from zoneinfo import ZoneInfo

    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    if now.weekday() < 5 and (now.hour, now.minute) < (15, 45):
        return now.date().isoformat()
    return None


def _rows(df, symbol: str, exchange: str, token: str, after: str = "0000-00-00") -> list:
    rows = []
    skip = _unfinished_day(exchange)
    for idx, r in df.iterrows():
        d = str(idx.date())[:10]
        if d <= after or d == skip:
            continue
        try:
            vol = r["Volume"]
            rows.append(Candle(
                token=token, exchange=exchange, symbol=symbol, date=d,
                open=float(r["Open"]), high=float(r["High"]), low=float(r["Low"]),
                close=float(r["Close"]), volume=int(vol) if not pd.isna(vol) else 0,
            ))
        except Exception:
            continue
    return rows


def _meta_index(db: Session) -> dict:
    return {(m.token, m.exchange): m for m in db.scalars(select(InstrumentMeta)).all()}


def _remember_ticker(db: Session, metas: dict, symbol: str, exchange: str, token: str,
                     ticker: str | None) -> None:
    m = metas.get((token, exchange))
    if m is None:
        m = InstrumentMeta(token=token, exchange=exchange, symbol=symbol)
        db.add(m)
        metas[(token, exchange)] = m
    if ticker and m.yahoo_ticker != ticker:
        m.yahoo_ticker = ticker


def last_cache_date(db: Session) -> str | None:
    return db.scalar(select(func.max(Candle.date)))


def _last_expected_trading_day() -> str:
    """Most recent weekday (crude — ignores holidays, which is fine for a
    'is the cache behind?' check)."""
    d = date.today()
    while d.weekday() >= 5:  # Sat=5, Sun=6
        d -= timedelta(days=1)
    return d.isoformat()


def is_stale(db: Session) -> bool:
    hi = last_cache_date(db)
    return hi is None or hi < _last_expected_trading_day()


def _chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def update_recent_candles(db: Session | None = None, chunk: int = 120) -> dict:
    """Append any new daily bars for every cached symbol. Returns a summary.
    Each listing's download window is sized to its own gap, and BSE listings fall
    back to the symbol ticker when Yahoo drops the numeric scrip code. Manages its own session (so a caller's connection isn't held for the whole
    multi-minute run) unless one is passed in."""
    if STATUS["updating"]:
        return {"skipped": "already running"}
    with _lock:
        STATUS.update(updating=True, added=0, message="fetching recent bars…",
                      started_at=time.time(), dl_started_at=None, total=0, done=0, pct=0.0)

    from ..database import SessionLocal
    own = db is None
    if own:
        db = SessionLocal()
    try:
        combos = db.execute(
            select(Candle.symbol, Candle.exchange, Candle.token).distinct()
        ).all()
        # Newest stored date per listing, plus its close (SQLite takes a bare
        # column from the MAX() row) — used to spot re-adjusted history below.
        maxdate, lastclose = {}, {}
        for s_, e_, d_, c_ in db.execute(text(
                "SELECT symbol, exchange, MAX(date), close FROM candles "
                "GROUP BY symbol, exchange")).all():
            maxdate[(s_, e_)], lastclose[(s_, e_)] = d_, c_
        metas = _meta_index(db)
        today = date.today()
        # Group by how far behind each listing is, so a stock frozen for weeks
        # gets a window long enough to close its gap (a 1-month pull can't).
        groups: dict[str, dict] = {}
        info: dict = {}
        from ..data.history import is_junk_symbol
        for s, e, tok in combos:
            # Test scrips (NSETEST…) get dummy bars dated *today* from Yahoo,
            # which would make the whole cache look a day ahead of the market.
            if e not in ("NSE", "BSE", "US") or (e != "US" and is_junk_symbol(s)):
                continue
            last = maxdate.get((s, e), "2000-01-01")
            try:
                behind = (today - date.fromisoformat(last)).days
            except ValueError:
                behind = 9999
            m = metas.get((tok, e))
            # Long-dead tickers (delisted / suspended — Yahoo has nothing under
            # any candidate) are retried weekly, not with a 5-year pull daily.
            if (behind > 30 and m is not None and m.history_status == "no_data"
                    and m.history_checked_at
                    and datetime.utcnow() - m.history_checked_at < timedelta(days=7)):
                continue
            key = (s, e, tok)
            groups.setdefault(_period_for(behind), {})[key] = _candidates(
                s, e, tok, m.yahoo_ticker if m else None)
            info[key] = last

        STATUS["total"] = sum(len({c[0] for c in items.values()}) for items in groups.values())
        STATUS["dl_started_at"] = time.time()   # planning (cache scan) done; downloads start
        added = 0
        readjusted: dict = {}   # key -> candidates, for listings Yahoo re-adjusted
        for per, items in groups.items():
            STATUS["message"] = f"fetching recent bars ({len(items)} stocks, {per} window)…"
            found = fetch_with_fallback(items, per, chunk)
            now = datetime.utcnow()
            for (s, e, tok) in items:
                if (s, e, tok) in found or per == "1mo":
                    continue
                # Weeks behind and still nothing from Yahoo: park it for a week.
                _remember_ticker(db, metas, s, e, tok, None)
                metas[(tok, e)].history_status = "no_data"
                metas[(tok, e)].history_checked_at = now
            for (s, e, tok), (tk, df) in found.items():
                if tk != items[(s, e, tok)][0] or (tok, e) not in metas:
                    _remember_ticker(db, metas, s, e, tok, tk)
                if per != "1mo":
                    metas[(tok, e)].history_status = "ok"
                    metas[(tok, e)].history_checked_at = now
                if _history_readjusted(df, info[(s, e, tok)], lastclose.get((s, e))):
                    # Split / bonus: the stored history is on the old basis.
                    # Don't append new-basis bars to it — replace it whole below.
                    readjusted[(s, e, tok)] = [tk]
                    continue
                rows = _rows(df, s, e, tok, after=info[(s, e, tok)])
                if rows:
                    db.bulk_save_objects(rows)
                    added += len(rows)
            db.commit()
            STATUS["added"] = added

        repaired = {}
        if readjusted:
            STATUS["message"] = f"re-downloading full history for {len(readjusted)} split/bonus stocks…"
            repaired = refetch_full_history(db, readjusted)
            added += repaired.get("bars", 0)

        hi = last_cache_date(db)
        if STATUS["done"] >= 500:   # a real run: learn its download pace for next time
            STATUS["seconds_per_ticker"] = round(
                (time.time() - STATUS["dl_started_at"]) / STATUS["done"], 4)
        note = f" · re-adjusted {len(readjusted)} (split/bonus)" if readjusted else ""
        STATUS.update(updating=False, last_run=datetime.utcnow().isoformat(),
                      added=added, last_date=hi,
                      message=f"added {added} bars, cache → {hi}{note}")
        return {"added": added, "last_date": hi,
                "readjusted": sorted(k[0] for k in readjusted),
                "repaired": repaired.get("replaced", [])}
    except Exception as exc:  # noqa: BLE001
        STATUS.update(updating=False, message=f"error: {exc}")
        return {"error": str(exc)}
    finally:
        if own:
            db.close()



# ── Corporate actions (splits / bonus issues) ──────────────────────────
# Yahoo's history is split-adjusted (auto_adjust=True). When a stock splits,
# Yahoo rescales every past bar — but the cache only ever APPENDS, so the bars
# already stored stay on the old basis and the split shows up as a fake crash
# (Tech Mahindra 1:1 bonus on 2026-11-04: stored ₹1,789 → ₹891; Yahoo ₹894 → ₹891).
# Fix: compare Yahoo's fresh value for the last stored day with what we stored;
# if they disagree by more than a dividend's worth, replace the whole history.

#: Max |fresh/stored − 1| on the same day before history counts as re-adjusted.
#: Dividend adjustments are ~0.5–2%; the smallest common bonus (1:10) is ~9%.
READJUST_TOLERANCE = 0.05


def _history_readjusted(df, last_date: str, stored_close: float | None) -> bool:
    if not stored_close or stored_close <= 0 or df is None or df.empty:
        return False
    for idx, r in df.iterrows():
        if str(idx.date())[:10] == last_date:
            try:
                fresh = float(r["Close"])
            except (TypeError, ValueError):
                return False
            return fresh > 0 and abs(fresh / stored_close - 1.0) > READJUST_TOLERANCE
    return False   # last stored day not in the window — nothing to compare


def refetch_full_history(db: Session, items: dict, years: int = 12, chunk: int = 60) -> dict:
    """Replace the stored history of each listing with Yahoo's current (adjusted)
    history. items: (symbol, exchange, token) -> candidate tickers. A listing
    Yahoo returns nothing for keeps its old bars rather than losing them."""
    found = fetch_with_fallback(items, f"{years}y", chunk)
    replaced, bars = [], 0
    for (s, e, tok), (_tk, df) in found.items():
        rows = _rows(df, s, e, tok)
        if len(rows) < 20:   # implausibly short — keep what we have
            continue
        db.execute(delete(Candle).where(Candle.token == tok, Candle.exchange == e))
        db.bulk_save_objects(rows)
        db.commit()
        replaced.append(s)
        bars += len(rows)
    return {"replaced": replaced, "bars": bars,
            "not_found": sorted(k[0] for k in items if k not in found)}


#: A one-day move this large is almost never a real trade on Indian exchanges
#: (most stocks have 5–20% circuit limits) — it's a split/bonus or a data error.
JUMP_LOW, JUMP_HIGH = 0.6, 1.7


def find_suspect_jumps(db: Session, since: str) -> list[tuple]:
    """(symbol, exchange, token, date, prev_close, close) for every one-day move
    beyond the circuit-limit band since `since` (NSE/BSE only, junk excluded)."""
    from ..data.history import is_junk_symbol

    rows = db.execute(text(
        "WITH b AS (SELECT symbol, exchange, token, date, close, "
        "LAG(close) OVER (PARTITION BY symbol, exchange ORDER BY date) AS pc "
        "FROM candles WHERE date >= :since AND exchange IN ('NSE','BSE')) "
        "SELECT symbol, exchange, token, date, pc, close FROM b "
        "WHERE pc > 0 AND (close / pc < :lo OR close / pc > :hi) ORDER BY date"),
        {"since": since, "lo": JUMP_LOW, "hi": JUMP_HIGH}).all()
    return [tuple(r) for r in rows if not is_junk_symbol(r[0])]


def repair_corporate_actions(since: str = "2026-07-01") -> dict:
    """One-off / on-demand: re-download full adjusted history for every listing
    with a circuit-breaking one-day jump since `since`. Where Yahoo shows no such
    jump (a split it has since adjusted for), the fake crash disappears; a real
    move stays, because Yahoo shows it too."""
    from ..database import SessionLocal

    db = SessionLocal()
    try:
        jumps = find_suspect_jumps(db, since)
        metas = _meta_index(db)
        items = {}
        for s, e, tok, *_ in jumps:
            m = metas.get((tok, e))
            items[(s, e, tok)] = _candidates(s, e, tok, m.yahoo_ticker if m else None)
        res = refetch_full_history(db, items) if items else {"replaced": [], "bars": 0, "not_found": []}
        still = find_suspect_jumps(db, since)
        return {"suspect_listings": len(items), **res,
                "jumps_before": len(jumps), "jumps_after": len(still),
                "remaining": [(s, d, round(pc, 2), round(c, 2)) for s, _e, _t, d, pc, c in still][:40]}
    finally:
        db.close()


def status(db: Session) -> dict:
    return {**STATUS, **progress(), "cache_last_date": last_cache_date(db), "stale": is_stale(db)}


def progress() -> dict:
    """Elapsed / estimated-remaining seconds for a running update. Uses this
    run's own pace once a few batches are in; until then the last run's pace
    (or the measured default)."""
    if not STATUS["updating"] or not STATUS["started_at"]:
        return {"elapsed_seconds": None, "eta_seconds": None, "percent": None}
    elapsed = time.time() - STATUS["started_at"]
    total, done = STATUS["total"], STATUS["done"]
    if total <= 0 or not STATUS["dl_started_at"]:   # still reading the cache
        return {"elapsed_seconds": round(elapsed), "eta_seconds": None, "percent": 0,
                "phase": "reading cache"}
    dl = time.time() - STATUS["dl_started_at"]
    # This run's own download pace once a couple of batches are in (planning
    # time excluded); before that, the last run's pace.
    pace = dl / done if done >= 240 else STATUS["seconds_per_ticker"]
    eta = max(0.0, (total - done) * pace)
    # Fallback tickers can grow `total` mid-run; never let the bar move backwards.
    STATUS["pct"] = max(STATUS["pct"], round(100 * min(done, total) / total, 1))
    return {"elapsed_seconds": round(elapsed), "eta_seconds": round(eta),
            "percent": STATUS["pct"], "phase": "downloading"}
