"""Offline backtest-engine verification on SYNTHETIC data — no Angel login.

Proves the engine end to end (signals -> portfolio sim -> costs -> metrics) and
that costs actually reduce returns. Run:
    cd backend && .venv/bin/python scripts/backtest_demo.py
"""

import pathlib
import sys
from datetime import date, timedelta

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.strategy.backtest import BacktestParams, run_backtest  # noqa: E402


def make_synthetic(n_symbols: int = 60, n_days: int = 800, seed: int = 7) -> dict:
    rng = np.random.default_rng(seed)
    dates, cur = [], date(2022, 1, 3)
    while len(dates) < n_days:
        if cur.weekday() < 5:  # weekdays only
            dates.append(cur.isoformat())
        cur += timedelta(days=1)

    data: dict[str, dict] = {}
    for s in range(n_symbols):
        rets = rng.normal(0.0004, 0.02, n_days)
        # Inject a few momentum bursts so +30%/15d signals actually fire.
        for _ in range(int(rng.integers(2, 6))):
            i = int(rng.integers(20, n_days - 40))
            rets[i : i + 10] += rng.normal(0.035, 0.01, 10)
        close = 100 * np.exp(np.cumsum(rets))
        open_ = np.concatenate([[close[0]], close[:-1]]) * (
            1 + rng.normal(0, 0.002, n_days)
        )
        data[f"SYN{s:03d}"] = {"dates": dates, "open": open_, "close": close}
    return data


def show(label: str, res: dict) -> None:
    print(f"\n=== {label} ===")
    s = res.get("summary")
    if not s:
        print("   ", res.get("error"))
        return
    pf, v = res["portfolio"], res["verdict"]
    print(
        f"  trades={s['n_trades']}  win={s['win_rate']:.1%}  "
        f"avg_gross={s['avg_gross_ret']:.2%}  avg_net={s['avg_net_ret']:.2%}  "
        f"PF={s['profit_factor']:.2f}  cost={s['avg_cost_bps']:.0f}bps"
    )
    print(
        f"  portfolio: total={pf['total_return']:.1%}  CAGR={pf['cagr']:.1%}  "
        f"maxDD={pf['max_drawdown']:.1%}  sharpe={pf['sharpe']:.2f}"
    )
    print(f"  verdict: {v['note']} (executable={v['executable']})")


if __name__ == "__main__":
    data = make_synthetic()
    long_res = run_backtest(data, BacktestParams(side="long", direction="up"))
    short_res = run_backtest(data, BacktestParams(side="short", direction="up"))
    show("Momentum long  (+30%/15d)", long_res)
    show("Reversion short (+30%/15d, research only)", short_res)

    s = long_res["summary"]
    assert s["n_trades"] > 0, "expected signals in synthetic data"
    assert s["avg_net_ret"] < s["avg_gross_ret"], "costs must reduce returns"
    assert long_res["equity_curve"], "expected an equity curve"
    print("\nBacktest engine smoke test: PASS")
