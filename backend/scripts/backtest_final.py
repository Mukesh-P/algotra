"""Event-driven backtest of the Final-score TRADING RULESET — realism-hardened.

Point-in-time, no look-ahead on prices:
  • Entry universe: NSE '-EQ' in an uptrend (close > 50EMA > 200EMA), positive 6m
    momentum, AND passing a hard LIQUIDITY FLOOR (20-day median ₹ turnover).
  • Ranking: technical core of the Final score (trend + near-52wk-high + RS-rank).
  • Entry gate: only buy when NIFTY > its 200-EMA (market-regime gate).
  • Rotation: monthly scan fills up to N equal-weight slots.
  • Exit ladder (checked DAILY on the close): stop-loss -8% or trend break (close<50EMA).
  • FILLS: every order is executed at the NEXT trading day's OPEN (no same-close
    look-ahead) — signal seen at today's close, filled tomorrow.
  • Costs: full Indian delivery stack + price-tiered slippage at both ends.
  • Reports IN-SAMPLE vs OUT-OF-SAMPLE split + per-year returns (walk-forward view).

HONEST LIMITATIONS (stated loudly):
  1. SURVIVORSHIP: the cache holds only stocks listed TODAY, so companies delisted
     2018–2026 are absent. This inflates results and CANNOT be fixed without
     delisted-stock data we don't have.
  2. The fundamental half of the Final score (Quality/Value/Ownership) is a CURRENT
     snapshot — not historical — so it can't drive a past-dated decision without
     look-ahead. This tests the TECHNICAL TIMING engine + exit discipline only.
  3. ADX<20 exit approximated by the 50-EMA break to stay point-in-time and fast.
"""

from __future__ import annotations

import argparse
from bisect import bisect_right
from datetime import datetime

import numpy as np

from app.data import history
from app.database import SessionLocal, init_db
from app.strategy.backtest import _max_drawdown, _slip_for
from app.strategy.costs import CostModel


def _ema(x: np.ndarray, span: int) -> np.ndarray:
    a = 2.0 / (span + 1.0)
    out = np.empty_like(x)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out


def _rolling_max(x: np.ndarray, w: int) -> np.ndarray:
    import pandas as pd
    return pd.Series(x).rolling(w, min_periods=1).max().to_numpy()


def _rolling_median(x: np.ndarray, w: int) -> np.ndarray:
    import pandas as pd
    return pd.Series(x).rolling(w, min_periods=1).median().to_numpy()


def _fetch_nifty() -> tuple[list[str], np.ndarray]:
    """NIFTY (dates, close) — retried, since yfinance intermittently returns empty."""
    import time

    import pandas as pd
    import yfinance as yf
    for attempt in range(5):
        df = yf.download("^NSEI", period="12y", interval="1d", progress=False, auto_adjust=True)
        if df is not None and len(df):
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            close = np.asarray(df["Close"], dtype=float).ravel()
            dates = [str(d.date()) for d in df.index]
            return dates, close
        time.sleep(5 * (attempt + 1))
    raise RuntimeError("Could not fetch ^NSEI from yfinance after retries.")


def _cagr(start_eq: float, end_eq: float, d0: str, d1: str) -> float:
    yrs = max((datetime.strptime(d1, "%Y-%m-%d") - datetime.strptime(d0, "%Y-%m-%d")).days / 365.25, 1e-9)
    return (end_eq / start_eq) ** (1 / yrs) - 1.0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slots", type=int, default=15)
    ap.add_argument("--rebalance-days", type=int, default=21)
    ap.add_argument("--stop-loss", type=float, default=-0.08)
    ap.add_argument("--since", default="2018-01-01")
    ap.add_argument("--capital", type=float, default=1_000_000.0)
    ap.add_argument("--min-price", type=float, default=20.0)
    ap.add_argument("--min-turnover", type=float, default=10_000_000.0,
                    help="min 20-day median daily ₹ turnover (default ₹1 crore)")
    ap.add_argument("--split-date", default="2022-07-01", help="in-sample / out-of-sample boundary")
    ap.add_argument("--no-gate", action="store_true")
    ap.add_argument("--fund-gate", action="store_true",
                    help="only trade names that TODAY pass a quality screen (look-ahead — disclosed)")
    ap.add_argument("--trailing-stop", type=float, default=0.0,
                    help="exit if price falls this fraction from its peak since entry (0=off, use fixed stop)")
    args = ap.parse_args()

    init_db()
    db = SessionLocal()
    print(f"Loading OHLCV since {args.since} ...", flush=True)
    panel = history.load_ohlcv(db, since=args.since)
    from app.services import screening
    fmap = screening.fundamentals_map(db) if args.fund_gate else {}
    db.close()

    def quality_ok(s: str) -> bool:
        """Today's-snapshot quality screen (LOOK-AHEAD, disclosed): decent ROE, no
        promoter pledge, and real ownership conviction."""
        f = fmap.get(s)
        if not f or f.get("roe") is None or f.get("roe") < 15:
            return False
        if f.get("pledge") != 0:
            return False
        inst = (f.get("fii") or 0) + (f.get("dii") or 0)
        return inst >= 10 or (f.get("promoter") or 0) >= 50
    panel = {s: b for s, b in panel.items() if s.endswith("-EQ") and len(b["close"]) >= 260}
    print(f"{len(panel)} NSE-EQ symbols; precomputing indicators + liquidity ...", flush=True)

    pre: dict[str, dict] = {}
    for s, b in panel.items():
        c = b["close"]
        pre[s] = {
            "dates": b["dates"], "open": b["open"], "close": c,
            "ema50": _ema(c, 50), "ema200": _ema(c, 200), "hi252": _rolling_max(c, 252),
            "turnover": _rolling_median(c * b["volume"], 20),
        }
    cal = sorted({d for p in pre.values() for d in p["dates"]})
    cal = [d for d in cal if d >= args.since]
    print(f"{len(cal)} trading days.", flush=True)

    nifty_dates, nifty_close = _fetch_nifty()
    gate_dates, gate_ok = nifty_dates, nifty_close > _ema(nifty_close, 200)

    def market_ok(d: str) -> bool:
        if args.no_gate:
            return True
        j = bisect_right(gate_dates, d) - 1
        return bool(gate_ok[j]) if j >= 0 else True

    def bar(s: str, d: str) -> int:
        """Index of stock s's bar dated exactly d, or -1 if it didn't trade that day."""
        i = bisect_right(pre[s]["dates"], d) - 1
        return i if i >= 0 and pre[s]["dates"][i] == d else -1

    def asof(s: str, d: str) -> int:
        return bisect_right(pre[s]["dates"], d) - 1

    cost = CostModel()
    N = args.slots
    cash = args.capital
    positions: dict[str, dict] = {}
    pending_sell: set[str] = set()
    pending_sell_reason: dict[str, str] = {}
    pending_buy: dict[str, float] = {}
    curve: list[dict] = []
    n_trades = wins = 0
    exit_reasons: dict[str, int] = {}

    def sell_at(s: str, open_px: float, reason: str) -> None:
        nonlocal cash, n_trades, wins
        pos = positions.pop(s)
        proceeds = pos["shares"] * open_px
        slip = _slip_for(open_px, 0.001, "tiered") * proceeds + \
            _slip_for(pos["entry_price"], 0.001, "tiered") * pos["entry_val"]
        fees = cost.round_trip(pos["entry_val"], proceeds)["total"] + slip
        cash += proceeds - fees
        n_trades += 1
        wins += 1 if proceeds - fees > pos["entry_val"] else 0
        exit_reasons[reason] = exit_reasons.get(reason, 0) + 1

    def mark(d: str) -> float:
        tot = cash
        for s, p in positions.items():
            i = asof(s, d)
            tot += p["shares"] * (float(pre[s]["close"][i]) if i >= 0 else p["entry_price"])
        return tot

    for di, d in enumerate(cal):
        # 1) Fill yesterday's queued orders at TODAY's open (skip names not trading today).
        for s in list(pending_sell):
            i = bar(s, d)
            if i >= 0 and s in positions:
                sell_at(s, float(pre[s]["open"][i]), pending_sell_reason.get(s, "exit"))
                pending_sell.discard(s)
        for s in list(pending_buy):
            i = bar(s, d)
            if i < 0:
                continue
            alloc = pending_buy.pop(s)
            alloc = min(alloc, cash)
            if alloc >= 1000 and s not in positions and len(positions) < N:
                px = float(pre[s]["open"][i])
                if px > 0:
                    cash -= alloc
                    positions[s] = {"entry_price": px, "entry_val": alloc,
                                    "shares": alloc / px, "peak": px}
        pending_buy.clear()

        # 2) Exit signals on today's CLOSE → queue for tomorrow's open.
        for s in list(positions.keys()):
            i = bar(s, d)
            if i < 0:
                continue
            px = float(pre[s]["close"][i])
            pos = positions[s]
            pos["peak"] = max(pos["peak"], px)
            if args.trailing_stop > 0 and px <= pos["peak"] * (1 - args.trailing_stop):
                pending_sell.add(s); pending_sell_reason[s] = "trailing-stop"
            elif args.trailing_stop == 0 and px / pos["entry_price"] - 1.0 <= args.stop_loss:
                pending_sell.add(s); pending_sell_reason[s] = "stop-loss"
            elif px < pre[s]["ema50"][i]:
                pending_sell.add(s); pending_sell_reason[s] = "trend-break"

        # 3) Monthly scan → queue buys for tomorrow's open.
        if di % args.rebalance_days == 0 and market_ok(d):
            free = N - (len(positions) - len(pending_sell))
            if free > 0:
                cands = []
                for s, p in pre.items():
                    i = bar(s, d)
                    if i < 252:
                        continue
                    c = float(p["close"][i])
                    if c < args.min_price or c <= 0 or p["turnover"][i] < args.min_turnover:
                        continue
                    if args.fund_gate and not quality_ok(s):
                        continue
                    if not (c > p["ema50"][i] > p["ema200"][i]):
                        continue
                    ret6 = c / p["close"][i - 126] - 1.0 if p["close"][i - 126] > 0 else -9
                    if ret6 <= 0:
                        continue
                    sc = 7 + (5 if p["ema50"][i] > p["ema50"][i - 20] else 0) + \
                        (6 if c >= 0.90 * p["hi252"][i] else 0)
                    cands.append([s, ret6, sc])
                if cands:
                    r6 = np.array([x[1] for x in cands])
                    pct = np.empty(len(r6)); pct[r6.argsort()] = np.linspace(0, 100, len(r6))
                    for k, x in enumerate(cands):
                        x[2] += (5 if pct[k] >= 80 else 0) + 5 * pct[k] / 100.0
                    cands.sort(key=lambda x: -x[2])
                    eq_now = mark(d)
                    held_or_queued = set(positions) | set(pending_buy)
                    for s, _r, _sc in cands:
                        if len(pending_buy) >= free:
                            break
                        if s not in held_or_queued:
                            pending_buy[s] = eq_now / N

        curve.append({"date": d, "equity": mark(d)})

    eq = np.array([c["equity"] for c in curve], dtype=float)
    dates = [c["date"] for c in curve]
    full_cagr = _cagr(args.capital, eq[-1], dates[0], dates[-1])

    # Walk-forward split.
    si = next((k for k, dd in enumerate(dates) if dd >= args.split_date), len(dates) // 2)
    is_cagr = _cagr(eq[0], eq[si], dates[0], dates[si])
    oos_cagr = _cagr(eq[si], eq[-1], dates[si], dates[-1])

    # Per-year returns.
    yearly: dict[str, float] = {}
    by_year: dict[str, list[int]] = {}
    for k, dd in enumerate(dates):
        by_year.setdefault(dd[:4], []).append(k)
    for y, ks in by_year.items():
        yearly[y] = eq[ks[-1]] / eq[ks[0]] - 1.0

    # NIFTY benchmark over the same window (reuse the already-fetched series).
    lo = bisect_right(nifty_dates, dates[0]) - 1
    hi = bisect_right(nifty_dates, dates[-1]) - 1
    lo = max(lo, 0)
    nifty_cagr = _cagr(nifty_close[lo], nifty_close[hi], dates[0], dates[-1])

    print("\n" + "=" * 62)
    print(f"  FINAL-SCORE RULESET — HARDENED  ({dates[0]} → {dates[-1]})")
    print("=" * 62)
    stop_desc = f"trailing {args.trailing_stop*100:.0f}%" if args.trailing_stop > 0 else f"fixed stop {args.stop_loss*100:.0f}%"
    print(f"  Slots {N} · monthly · {stop_desc} · next-open fills · gate {'OFF' if args.no_gate else 'ON'} · "
          f"fund-gate {'ON' if args.fund_gate else 'OFF'}")
    print(f"  min ₹{args.min_price:g} · min 20d turnover ₹{args.min_turnover/1e7:.2f} cr")
    print("-" * 62)
    print(f"  Total return          : {(eq[-1]/args.capital-1)*100:>8.1f}%")
    print(f"  CAGR (full)           : {full_cagr*100:>8.1f}%")
    print(f"  Max drawdown          : {_max_drawdown(eq)*100:>8.1f}%")
    print(f"  Trades / win-rate     : {n_trades} / {(wins/n_trades*100 if n_trades else 0):.0f}%")
    print(f"  Exit reasons          : {exit_reasons}")
    print("-" * 62)
    print(f"  In-sample  CAGR ({dates[0][:4]}–{args.split_date[:7]}) : {is_cagr*100:>7.1f}%")
    print(f"  OUT-of-sample CAGR ({args.split_date[:7]}+)  : {oos_cagr*100:>7.1f}%   <-- the honest test")
    print("-" * 62)
    print("  Per-year return:")
    for y in sorted(yearly):
        print(f"     {y}: {yearly[y]*100:>7.1f}%")
    print("-" * 62)
    print(f"  NIFTY buy & hold CAGR : {nifty_cagr*100:>8.1f}%")
    v = "BEAT" if full_cagr > nifty_cagr else "LAGGED"
    print(f"  >>> Full-period {v} NIFTY by {(full_cagr-nifty_cagr)*100:+.1f}% CAGR")
    print(f"  >>> OUT-OF-SAMPLE {'BEAT' if oos_cagr>nifty_cagr else 'LAGGED'} NIFTY "
          f"by {(oos_cagr-nifty_cagr)*100:+.1f}% CAGR")
    print("=" * 62)


if __name__ == "__main__":
    main()
