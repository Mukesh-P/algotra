"""Trigger-variant backtest — the REAL VCP method. Instead of "buy the quiet
coil", it tests: when a stock BREAKS its 20-day high on heavy volume, does a
prior COIL (tight, contracted consolidation) make that breakout more likely to
run? Compares coil-preceded breakouts vs all breakouts vs non-coil breakouts.

    cd backend && .venv/bin/python -m scripts.backtest_prebreakout_trigger
"""

from __future__ import annotations

import numpy as np

from app.data import history
from app.database import SessionLocal, init_db

MIN_TURNOVER = 2_500_000.0
FWD = 10
VOL_MULT = 1.5   # breakout volume vs 20-day average


def main() -> None:
    init_db()
    db = SessionLocal()
    print("Loading NSE OHLCV since 2019 …", flush=True)
    panel = history.load_ohlcv(db, since="2019-01-01", exchanges=("NSE",))
    db.close()
    panel = {s: b for s, b in panel.items() if s.endswith("-EQ") and len(b["close"]) >= 300}
    print(f"{len(panel)} symbols; scanning for breakouts …", flush=True)

    buckets = {k: {"n": 0, "hit5": 0, "hit10": 0, "fwd10": []} for k in ("all_bo", "coil_bo", "noncoil_bo")}

    for s, b in panel.items():
        close, high, low, vol = b["close"], b["high"], b["low"], b["volume"]
        ret = np.concatenate([[0.0], np.diff(close) / close[:-1]])
        n = len(close)
        for i in range(80, n - FWD - 1):
            # liquidity
            if np.median(close[i - 20:i] * vol[i - 20:i]) < MIN_TURNOVER:
                continue
            # breakout: close makes a new 20-day high on >1.5x volume
            if not (close[i] > high[i - 20:i].max() and vol[i] > VOL_MULT * vol[i - 20:i].mean()):
                continue
            # coil-preceded? tight + contracted in the days BEFORE the breakout
            pre_vol = ret[i - 11:i - 1].std()
            ref_vol = ret[i - 51:i - 1].std()
            contracted = ref_vol > 0 and pre_vol < 0.6 * ref_vol
            rng = np.mean((high[i - 6:i - 1] - low[i - 6:i - 1]) / close[i - 6:i - 1])
            tight = rng < 0.04
            coil = contracted and tight

            entry = close[i]
            fwd = close[i + 1:i + 1 + FWD]
            fwd_max = fwd.max() / entry - 1.0
            fwd_10 = close[i + FWD] / entry - 1.0
            for key in (["all_bo"] + (["coil_bo"] if coil else ["noncoil_bo"])):
                bk = buckets[key]
                bk["n"] += 1
                bk["hit5"] += 1 if fwd_max >= 0.05 else 0
                bk["hit10"] += 1 if fwd_max >= 0.10 else 0
                bk["fwd10"].append(fwd_10)

    print("\n" + "=" * 70)
    print(f"  BREAKOUT-TRIGGER BACKTEST (NSE, 2019→, {FWD}-day forward from breakout)")
    print("=" * 70)
    print(f"  {'bucket':<16}{'breakouts':>10}{'≥+5% in 10d':>14}{'≥+10%':>9}{'avg 10d':>10}")
    print("-" * 70)
    labels = {"all_bo": "all breakouts", "coil_bo": "coil→breakout", "noncoil_bo": "non-coil breakout"}
    for k in ("all_bo", "coil_bo", "noncoil_bo"):
        bk = buckets[k]
        if bk["n"] == 0:
            continue
        n = bk["n"]
        print(f"  {labels[k]:<16}{n:>10}{bk['hit5']/n*100:>13.1f}%{bk['hit10']/n*100:>8.1f}%"
              f"{np.mean(bk['fwd10'])*100:>9.1f}%")
    print("-" * 70)
    a, c = buckets["all_bo"], buckets["coil_bo"]
    nc = buckets["noncoil_bo"]
    if c["n"] and nc["n"]:
        edge = c["hit5"] / c["n"] * 100 - nc["hit5"] / nc["n"] * 100
        print(f"  coil→breakout vs non-coil breakout (≥+5%): {edge:+.1f} pts  "
              f"({'coil filter HELPS' if edge > 3 else 'coil filter adds nothing'})")
    print("=" * 70)
    print("  Gross (no costs). 'hit' = forward 10-day MAX close ≥ threshold from breakout close.")


if __name__ == "__main__":
    main()
