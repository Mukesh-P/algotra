"""Portfolio backtester for the 30%/15-day strategy family.

Design choices that keep it honest (no look-ahead, costs everywhere):
  - Signal is computed on close[t]; the position is ENTERED at open[t+1] and
    EXITED at open[t+1+holding_days]. We never trade on the bar that produced
    the signal.
  - Fills include slippage (worse price on both entry and exit).
  - Every round trip pays the full Indian delivery cost stack (see costs.py).
  - A single symbol holds at most one open position at a time.
  - Capital is split into `max_positions` equal slices; new signals are skipped
    when no slice or cash is free (a real constraint that curbs over-fitting).

`side='short'` is supported for research only — you cannot short in cash
delivery. It answers "do +30%/15d moves continue or revert?" but is not
executable on this platform.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

from .costs import CostModel
from .signals import signal_indices


@dataclass
class BacktestParams:
    lookback: int = 15
    threshold: float = 0.30
    direction: str = "up"        # trigger: 'up' (+thr) or 'down' (-thr)
    side: str = "long"           # 'long' (momentum) or 'short' (reversion)
    holding_days: int = 15
    capital: float = 1_000_000.0
    max_positions: int = 10
    slippage_pct: float = 0.001
    slippage_mode: str = "flat"      # 'flat' or 'tiered' (worse for cheap/illiquid)
    min_alloc: float = 5_000.0
    max_price: float | None = None   # only enter if the fill price is <= this (₹)
    cost: CostModel = field(default_factory=CostModel)

    @classmethod
    def from_dict(cls, d: dict) -> "BacktestParams":
        d = dict(d or {})
        cost = CostModel.from_dict(d.pop("cost", None))
        allowed = {f for f in cls.__dataclass_fields__ if f != "cost"}
        kwargs = {k: v for k, v in d.items() if k in allowed}
        return cls(cost=cost, **kwargs)


def _slip_for(price: float, base: float, mode: str) -> float:
    """Slippage as a fraction of price. 'tiered' penalizes cheap (illiquid)
    stocks — a crude but honest correction, since sub-₹100 names that just moved
    30% are thin and fill far worse than the flat assumption implies."""
    if mode != "tiered":
        return base
    if price >= 500:
        return max(base, 0.0015)   # 15 bps
    if price >= 200:
        return max(base, 0.0035)   # 35 bps
    if price >= 100:
        return max(base, 0.006)    # 60 bps
    if price >= 20:
        return max(base, 0.012)    # 120 bps
    return max(base, 0.025)        # 250 bps for sub-₹20 microcaps


def _max_drawdown(equity: np.ndarray) -> float:
    if equity.size == 0:
        return 0.0
    peak = np.maximum.accumulate(equity)
    dd = (equity - peak) / peak
    return float(dd.min())


def _downsample(curve: list[dict], max_points: int = 400) -> list[dict]:
    if len(curve) <= max_points:
        return curve
    step = math.ceil(len(curve) / max_points)
    sampled = curve[::step]
    if sampled[-1] is not curve[-1]:
        sampled.append(curve[-1])
    return sampled


def run_backtest(price_data: dict[str, dict], params: BacktestParams) -> dict:
    """price_data: {symbol: {'dates': [str], 'open': np.ndarray, 'close': np.ndarray}}"""
    base_slip = params.slippage_pct
    slip_mode = params.slippage_mode
    is_long = params.side == "long"

    # ── Stage 1: build trade candidates per symbol ────────────────────
    candidates: list[dict] = []
    per_symbol_dates: dict[str, np.ndarray] = {}
    per_symbol_close: dict[str, np.ndarray] = {}

    for symbol, data in price_data.items():
        dates = data["dates"]
        close = np.asarray(data["close"], dtype=float)
        open_ = np.asarray(data["open"], dtype=float)
        n = len(dates)
        if n < params.lookback + params.holding_days + 2:
            continue
        per_symbol_dates[symbol] = np.asarray(dates)
        per_symbol_close[symbol] = close

        for t in signal_indices(close, params.lookback, params.threshold, params.direction):
            entry_idx = t + 1
            exit_idx = t + 1 + params.holding_days
            if exit_idx >= n:
                continue
            entry_raw = open_[entry_idx]
            exit_raw = open_[exit_idx]
            if entry_raw <= 0 or exit_raw <= 0:
                continue
            if params.max_price is not None and entry_raw > params.max_price:
                continue  # price screen: only cheap stocks
            candidates.append(
                {
                    "symbol": symbol,
                    "entry_date": dates[entry_idx],
                    "exit_date": dates[exit_idx],
                    "entry_raw": entry_raw,
                    "exit_raw": exit_raw,
                }
            )

    if not candidates:
        return {"error": "No signals in the cached data for these parameters.",
                "params": _params_dict(params), "summary": None}

    candidates.sort(key=lambda c: (c["entry_date"], c["symbol"]))
    by_entry: dict[str, list[dict]] = {}
    for c in candidates:
        by_entry.setdefault(c["entry_date"], []).append(c)

    # Global trading calendar (union of all symbols' dates).
    global_dates = sorted({d for arr in per_symbol_dates.values() for d in arr.tolist()})

    def close_as_of(symbol: str, date: str) -> float:
        dts = per_symbol_dates[symbol]
        idx = int(np.searchsorted(dts, date, side="right")) - 1
        if idx < 0:
            return float("nan")
        return float(per_symbol_close[symbol][idx])

    # ── Stage 2: portfolio simulation ─────────────────────────────────
    cash = params.capital
    slice_cap = params.capital / max(1, params.max_positions)
    open_positions: list[dict] = []
    open_symbols: set[str] = set()
    trades: list[dict] = []
    equity_curve: list[dict] = []

    for d in global_dates:
        # 1) close positions whose exit date is today
        still_open = []
        for pos in open_positions:
            if pos["exit_date"] != d:
                still_open.append(pos)
                continue
            xslip = _slip_for(pos["exit_raw"], base_slip, slip_mode)
            exit_fill = pos["exit_raw"] * (1 - xslip) if is_long else pos["exit_raw"] * (1 + xslip)
            shares = pos["shares"]
            buy_value = pos["buy_value"]
            sell_value = exit_fill * shares
            gross = (exit_fill - pos["entry_fill"]) * shares if is_long \
                else (pos["entry_fill"] - exit_fill) * shares
            costs = params.cost.round_trip(buy_value, sell_value)["total"]
            net = gross - costs
            cash += buy_value + net
            trades.append(
                {
                    "symbol": pos["symbol"],
                    "entry_date": pos["entry_date"],
                    "exit_date": d,
                    "shares": shares,
                    "entry_fill": round(pos["entry_fill"], 2),
                    "exit_fill": round(exit_fill, 2),
                    "buy_value": round(buy_value, 2),
                    "gross_pnl": round(gross, 2),
                    "costs": round(costs, 2),
                    "net_pnl": round(net, 2),
                    "ret_gross": gross / buy_value,
                    "ret_net": net / buy_value,
                    "cost_bps": costs / buy_value * 1e4,
                }
            )
            open_symbols.discard(pos["symbol"])
        open_positions = still_open

        # 2) open new positions for today's signals
        for c in by_entry.get(d, []):
            if len(open_positions) >= params.max_positions:
                break
            if c["symbol"] in open_symbols:
                continue
            alloc = min(slice_cap, cash)
            if alloc < params.min_alloc:
                continue
            eslip = _slip_for(c["entry_raw"], base_slip, slip_mode)
            entry_fill = c["entry_raw"] * (1 + eslip) if is_long else c["entry_raw"] * (1 - eslip)
            shares = math.floor(alloc / entry_fill)
            if shares <= 0:
                continue
            buy_value = entry_fill * shares
            cash -= buy_value  # long: principal; short: margin reserved
            pos = {
                "symbol": c["symbol"],
                "entry_date": c["entry_date"],
                "exit_date": c["exit_date"],
                "entry_fill": entry_fill,
                "exit_raw": c["exit_raw"],
                "shares": shares,
                "buy_value": buy_value,
            }
            open_positions.append(pos)
            open_symbols.add(c["symbol"])

        # 3) mark-to-market equity
        mtm = 0.0
        for pos in open_positions:
            px = close_as_of(pos["symbol"], d)
            if math.isnan(px):
                px = pos["entry_fill"]
            if is_long:
                mtm += pos["shares"] * px
            else:
                mtm += pos["buy_value"] + (pos["entry_fill"] - px) * pos["shares"]
        equity_curve.append({"date": d, "equity": round(cash + mtm, 2)})

    return _summarize(params, trades, equity_curve)


def _params_dict(params: BacktestParams) -> dict:
    return {
        "lookback": params.lookback,
        "threshold": params.threshold,
        "direction": params.direction,
        "side": params.side,
        "holding_days": params.holding_days,
        "capital": params.capital,
        "max_positions": params.max_positions,
        "slippage_pct": params.slippage_pct,
        "slippage_mode": params.slippage_mode,
        "max_price": params.max_price,
        "cost": params.cost.to_dict(),
    }


def _summarize(params: BacktestParams, trades: list[dict], curve: list[dict]) -> dict:
    n = len(trades)
    if n == 0 or len(curve) < 2:
        return {"error": "No completed trades for these parameters.",
                "params": _params_dict(params), "summary": None}

    net_rets = np.array([t["ret_net"] for t in trades])
    gross_rets = np.array([t["ret_gross"] for t in trades])
    net_pnls = np.array([t["net_pnl"] for t in trades])
    gross_pnls = np.array([t["gross_pnl"] for t in trades])
    costs = np.array([t["costs"] for t in trades])

    wins = net_pnls[net_pnls > 0].sum()
    losses = -net_pnls[net_pnls < 0].sum()
    profit_factor = float(wins / losses) if losses > 0 else float("inf")

    equity = np.array([p["equity"] for p in curve], dtype=float)
    start_eq, end_eq = float(equity[0]), float(equity[-1])
    total_return = end_eq / start_eq - 1.0

    d0 = datetime.strptime(curve[0]["date"], "%Y-%m-%d")
    d1 = datetime.strptime(curve[-1]["date"], "%Y-%m-%d")
    years = max((d1 - d0).days / 365.25, 1e-9)
    cagr = (end_eq / start_eq) ** (1 / years) - 1.0 if start_eq > 0 else 0.0

    daily = np.diff(equity) / equity[:-1]
    sharpe = float(np.mean(daily) / np.std(daily) * math.sqrt(252)) if np.std(daily) > 0 else 0.0

    avg_net = float(net_rets.mean())
    survives = avg_net > 0 and profit_factor > 1.0

    return {
        "params": _params_dict(params),
        "summary": {
            "n_trades": n,
            "win_rate": float((net_pnls > 0).mean()),
            "avg_gross_ret": float(gross_rets.mean()),
            "avg_net_ret": avg_net,
            "median_net_ret": float(np.median(net_rets)),
            "profit_factor": profit_factor,
            "avg_cost_bps": float((costs / np.array([t["buy_value"] for t in trades])).mean() * 1e4),
            "gross_total_pnl": float(gross_pnls.sum()),
            "total_costs": float(costs.sum()),
            "net_total_pnl": float(net_pnls.sum()),
        },
        "portfolio": {
            "start_date": curve[0]["date"],
            "end_date": curve[-1]["date"],
            "start_equity": start_eq,
            "end_equity": end_eq,
            "total_return": total_return,
            "cagr": cagr,
            "max_drawdown": _max_drawdown(equity),
            "sharpe": sharpe,
        },
        "verdict": {
            "survives_costs": bool(survives),
            "executable": params.side == "long",
            "note": (
                "Edge is positive net of costs."
                if survives
                else "Edge does NOT survive costs at these parameters."
            ),
        },
        "equity_curve": _downsample(curve),
        "trades_sample": trades[-25:],
    }
