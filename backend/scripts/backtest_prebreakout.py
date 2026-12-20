"""Hit-rate backtest for the Pre-Breakout (coiled-spring) screen.

Point-in-time: at each sample date, score every liquid NSE stock using ONLY data
up to that date, bucket by setup label, then look FORWARD 10 trading days and
measure how often it actually popped. Compares each bucket to the baseline (the
whole liquid field) — the honest test of whether the coil signal has real value.

    cd backend && .venv/bin/python -m scripts.backtest_prebreakout
"""

from __future__ import annotations

import argparse
from datetime import datetime

import numpy as np
import pandas as pd

from app.data import history
from app.database import SessionLocal, init_db

MIN_TURNOVER = 2_500_000.0
FWD = 10          # forward window (trading days)
SAMPLE_EVERY = 5  # sample a date every N trading days


def _grade(x, thr, pts):
    for t, p in zip(thr, pts):
        if x <= t:
            return p
    return 0.0


def _ema(x, span):
    a = 2.0 / (span + 1.0)
    out = np.empty_like(x)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out


def _rsi_series(close):
    d = np.diff(close)
    up = np.clip(d, 0, None)
    dn = -np.clip(d, None, 0)
    ru = pd.Series(up).ewm(alpha=1 / 14, adjust=False).mean().to_numpy()
    rd = pd.Series(dn).ewm(alpha=1 / 14, adjust=False).mean().to_numpy()
    rs = np.divide(ru, rd, out=np.full_like(ru, 100.0), where=rd != 0)
    rsi = 100 - 100 / (1 + rs)
    return np.concatenate([[50.0], rsi])   # align to close index


def _score_at(i, close, high, low, vol, ema50, ema200, rsi_arr, ret, rs_rank):
    price = close[i]
    coil = 0.0
    if i >= 50 and ret[i - 50:i].std() > 0:
        coil += _grade(ret[i - 10:i].std() / ret[i - 50:i].std(), [0.35, 0.5, 0.65, 0.8], [22, 15, 8, 3])
    if i >= 60:
        r20 = (high[i - 20:i].max() - low[i - 20:i].min()) / price
        r60 = (high[i - 60:i].max() - low[i - 60:i].min()) / price
        if r60 > 0:
            coil += _grade(r20 / r60, [0.40, 0.55, 0.70], [10, 6, 3])
    rng7 = (high[i - 7:i].max() - low[i - 7:i].min()) / price
    coil += _grade(rng7, [0.04, 0.06, 0.08], [13, 8, 4])
    hi20 = high[i - 20:i].max()
    if price <= hi20 * 1.02:
        coil += _grade((hi20 - price) / hi20 if hi20 > 0 else 1, [0.03, 0.06, 0.10], [10, 6, 2])
    rsi = rsi_arr[i]
    coil += 8 if 45 <= rsi <= 58 else (3 if 40 <= rsi <= 63 else 0)

    volp = 0.0
    vol5, vol20 = vol[i - 5:i].mean(), vol[i - 20:i].mean()
    if vol20 > 0:
        volp += _grade(vol5 / vol20, [0.5, 0.7, 0.9], [7, 4, 1])
    volp += 5 if (close[i] > close[i - 1] and vol[i] > vol5) else 0

    ctx = 0.0
    ctx += 9 if price > ema200[i] else 0
    ctx += 4 if ema50[i] > ema50[i - 10] else 0
    hi52 = close[max(0, i - 252):i].max()
    ctx += 2 if price >= 0.80 * hi52 else 0
    ctx += _grade(-rs_rank, [-80, -60, -45], [10, 6, 3])
    return coil + volp + ctx


def _label(s):
    return "Primed" if s >= 80 else "Coiling" if s >= 66 else "Building" if s >= 50 else "Flat"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2019-01-01")
    args = ap.parse_args()

    init_db()
    db = SessionLocal()
    print(f"Loading NSE OHLCV since {args.since} …", flush=True)
    panel = history.load_ohlcv(db, since=args.since, exchanges=("NSE",))
    db.close()
    panel = {s: b for s, b in panel.items() if s.endswith("-EQ") and len(b["close"]) >= 300}
    print(f"{len(panel)} NSE-EQ symbols; precomputing …", flush=True)

    pre = {}
    for s, b in panel.items():
        c = b["close"]
        pre[s] = {
            "dates": b["dates"], "close": c, "high": b["high"], "low": b["low"], "vol": b["volume"],
            "ema50": _ema(c, 50), "ema200": _ema(c, 200), "rsi": _rsi_series(c),
            "ret": np.concatenate([[0.0], np.diff(c) / c[:-1]]),
        }
    cal = sorted({d for p in pre.values() for d in p["dates"]})
    from bisect import bisect_left
    idx_of = {s: {d: k for k, d in enumerate(p["dates"])} for s, p in pre.items()}

    # buckets: label -> lists of forward outcomes
    buckets: dict[str, dict] = {k: {"n": 0, "hit5": 0, "hit10": 0, "fwd10": [], "win": 0}
                                for k in ("Primed", "Coiling", "Building", "Flat", "ALL")}

    sample_dates = cal[260:len(cal) - FWD - 1:SAMPLE_EVERY]
    print(f"{len(sample_dates)} sample dates × liquid stocks …", flush=True)

    for d in sample_dates:
        # gather stocks trading on d with enough history + liquidity, plus ret3m for RS
        present = []
        for s, p in pre.items():
            i = idx_of[s].get(d)
            if i is None or i < 260 or i + FWD >= len(p["close"]):
                continue
            c = p["close"]
            turn = float(np.median(c[i - 20:i] * p["vol"][i - 20:i]))
            if turn < MIN_TURNOVER:
                continue
            ret3 = c[i] / c[i - 63] - 1 if c[i - 63] > 0 else -9
            present.append((s, i, ret3))
        if len(present) < 30:
            continue
        r3 = np.array([x[2] for x in present])
        rk = np.empty(len(r3))
        rk[r3.argsort()] = np.linspace(0, 100, len(r3))

        for j, (s, i, _r3) in enumerate(present):
            p = pre[s]
            c = p["close"]
            sc = _score_at(i, c, p["high"], p["low"], p["vol"], p["ema50"], p["ema200"],
                           p["rsi"], p["ret"], rk[j])
            lab = _label(sc)
            entry = c[i]
            fwd = c[i + 1:i + 1 + FWD]
            fwd_max = fwd.max() / entry - 1.0
            fwd_10 = c[i + FWD] / entry - 1.0
            for key in (lab, "ALL"):
                b = buckets[key]
                b["n"] += 1
                b["hit5"] += 1 if fwd_max >= 0.05 else 0
                b["hit10"] += 1 if fwd_max >= 0.10 else 0
                b["fwd10"].append(fwd_10)
                b["win"] += 1 if fwd_10 > 0 else 0

    print("\n" + "=" * 72)
    print(f"  PRE-BREAKOUT HIT-RATE BACKTEST  (NSE, {args.since}→, {FWD}-day forward)")
    print("=" * 72)
    print(f"  {'bucket':<10}{'setups':>8}{'≥+5% in 10d':>14}{'≥+10%':>9}{'avg 10d':>10}{'win%':>7}")
    print("-" * 72)
    for k in ("Primed", "Coiling", "Building", "Flat", "ALL"):
        b = buckets[k]
        if b["n"] == 0:
            continue
        n = b["n"]
        avg = float(np.mean(b["fwd10"])) * 100
        print(f"  {k:<10}{n:>8}{b['hit5']/n*100:>13.1f}%{b['hit10']/n*100:>8.1f}%"
              f"{avg:>9.1f}%{b['win']/n*100:>6.0f}%")
    print("-" * 72)
    base = buckets["ALL"]
    if base["n"]:
        b5 = base["hit5"] / base["n"] * 100
        for k in ("Primed", "Coiling"):
            b = buckets[k]
            if b["n"]:
                edge = b["hit5"] / b["n"] * 100 - b5
                print(f"  {k} ≥+5% edge vs field: {edge:+.1f} pts  "
                      f"({'REAL edge' if edge > 3 else 'no meaningful edge'})")
    print("=" * 72)
    print("  Note: gross (no costs/slippage); 'hit' = forward 10-day MAX close ≥ threshold.")


if __name__ == "__main__":
    main()
