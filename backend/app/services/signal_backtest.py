"""Backtest the Scanner's own signal: hold the top-N scored stocks, rebalance
every N trading days, pay realistic costs on turnover. This is the honest answer
to 'does a high score actually make money?' — a rank-and-rotate momentum test.

Approximation (kept deliberately simple and transparent):
  - At each rebalance we score every eligible stock AS OF that date (no look-ahead),
    take the top N equal-weighted, and hold to the next rebalance.
  - Costs = portfolio turnover × round-trip cost (Indian delivery taxes/brokerage
    + price-tiered slippage at the basket's median price).
"""

from __future__ import annotations

from bisect import bisect_right

import numpy as np
from sqlalchemy.orm import Session

from ..data import history
from ..strategy.backtest import _max_drawdown, _slip_for
from ..strategy.costs import CostModel
from . import scoring


def backtest_signal(
    db: Session,
    top_n: int = 15,
    rebalance_days: int = 21,
    min_price: float | None = None,
    max_price: float | None = None,
    slippage_mode: str = "tiered",
    capital: float = 1_000_000.0,
) -> dict:
    panel = history.load_price_data(db)
    if not panel:
        return {"error": "No cached candles."}
    dates_map = {s: panel[s]["dates"] for s in panel}
    close_map = {s: np.asarray(panel[s]["close"], dtype=float) for s in panel}
    cal = sorted({d for ds in dates_map.values() for d in ds})
    if len(cal) < 220:
        return {"error": "Not enough history to backtest."}

    cost = CostModel()

    def lidx(s: str, d: str) -> int:
        return bisect_right(dates_map[s], d) - 1

    rebal = list(range(200, len(cal) - 1, rebalance_days))
    if len(rebal) < 3:
        return {"error": "Not enough rebalance periods."}

    equity = capital
    curve: list[dict] = []
    prev: set[str] = set()
    turnovers: list[float] = []

    for k, ci in enumerate(rebal):
        d = cal[ci]
        cand: list[tuple] = []
        for s in panel:
            li = lidx(s, d)
            if li < scoring.MIN_BARS:
                continue
            close = close_map[s][: li + 1]
            price = float(close[-1])
            if price <= 0:
                continue
            if max_price is not None and price > max_price:
                continue
            if min_price is not None and price < min_price:
                continue
            f = scoring._factors(close)
            if f is None:
                continue
            cand.append((s, f[0], f[1], f[2], price))

        if len(cand) < top_n:
            curve.append({"date": d, "equity": round(equity, 2)})
            continue

        zm = scoring._z(np.array([c[1] for c in cand]))
        zt = scoring._z(np.array([c[2] for c in cand]))
        zq = scoring._z(np.array([c[3] for c in cand]))
        ranked = sorted(
            ((cand[j][0], 0.5 * zm[j] + 0.3 * zt[j] + 0.2 * zq[j], cand[j][4]) for j in range(len(cand))),
            key=lambda x: -x[1],
        )
        picks = ranked[:top_n]
        pick_syms = {p[0] for p in picks}

        turnover = 1.0 if not prev else len(pick_syms.symmetric_difference(prev)) / (2 * top_n)
        turnovers.append(turnover)

        med_price = float(np.median([p[2] for p in picks]))
        slip = _slip_for(med_price, 0.001, slippage_mode)
        notional = equity / top_n
        rt_taxes = cost.round_trip(notional, notional)["total"] / notional
        cost_rate = 2 * slip + rt_taxes
        equity *= 1 - turnover * cost_rate

        d_next = cal[rebal[k + 1]] if k + 1 < len(rebal) else cal[-1]
        rets = []
        for s, _sc, _pr in picks:
            p0 = close_map[s][lidx(s, d)]
            p1 = close_map[s][lidx(s, d_next)]
            if p0 > 0:
                rets.append(p1 / p0 - 1.0)
        equity *= 1 + (float(np.mean(rets)) if rets else 0.0)
        curve.append({"date": d, "equity": round(equity, 2)})
        prev = pick_syms

    eq = np.array([c["equity"] for c in curve], dtype=float)
    if eq.size < 2:
        return {"error": "No periods simulated."}
    total = eq[-1] / capital - 1.0
    from datetime import datetime
    d0 = datetime.strptime(curve[0]["date"], "%Y-%m-%d")
    d1 = datetime.strptime(curve[-1]["date"], "%Y-%m-%d")
    years = max((d1 - d0).days / 365.25, 1e-9)
    cagr = (eq[-1] / capital) ** (1 / years) - 1.0

    return {
        "params": {"top_n": top_n, "rebalance_days": rebalance_days,
                   "min_price": min_price, "max_price": max_price,
                   "slippage_mode": slippage_mode},
        "periods": len(curve),
        "avg_turnover": round(float(np.mean(turnovers)), 3),
        "total_return": float(total),
        "cagr": float(cagr),
        "max_drawdown": _max_drawdown(eq),
        "final_equity": round(float(eq[-1]), 2),
        "profitable": bool(total > 0),
        "equity_curve": curve[:: max(1, len(curve) // 200)],
    }
