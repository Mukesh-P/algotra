"""Paper-trading engine — a forward-stepping simulator over cached candles.

Everything here is SIMULATED; no broker orders are ever placed. It mirrors the
Phase 2 backtest exactly so paper results are comparable:
  - signal on close[D]  ->  pending BUY  ->  fill at open[D+1] (+slippage)
  - equal-weight slices (starting_capital / max_positions)
  - time-based exit after `holding_days`, filled at that day's open (-slippage)
  - full Indian delivery round-trip costs on exit

`step()` advances the simulation one trading day at a time using the local
calendar of cached dates, so you can replay history fast — or, in real use,
refresh the cache daily and step once per day.
"""

from __future__ import annotations

import math
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..data import history
from ..models import (
    Candle,
    PaperAccount,
    PaperEquity,
    PaperOrder,
    PaperPosition,
    PaperTrade,
)
from ..strategy.costs import CostModel

MIN_ALLOC = 5_000.0
CONFIG_FIELDS = ("lookback", "threshold", "holding_days", "max_positions", "slippage_pct")


def get_account(db: Session) -> PaperAccount | None:
    return db.get(PaperAccount, 1)


def reset(db: Session, cfg: dict) -> dict:
    for model in (PaperOrder, PaperPosition, PaperTrade, PaperEquity):
        db.execute(delete(model))
    acct = db.get(PaperAccount, 1)
    if acct is None:
        acct = PaperAccount(id=1)
        db.add(acct)
    capital = float(cfg.get("capital", cfg.get("starting_capital", 1_000_000)))
    acct.starting_capital = capital
    acct.cash = capital
    acct.lookback = int(cfg.get("lookback", 15))
    acct.threshold = float(cfg.get("threshold", 0.30))
    acct.holding_days = int(cfg.get("holding_days", 15))
    acct.max_positions = int(cfg.get("max_positions", 10))
    acct.slippage_pct = float(cfg.get("slippage_pct", 0.001))
    acct.as_of_date = None
    acct.started_at = datetime.utcnow()
    db.commit()
    return state(db)


class _Engine:
    def __init__(self, db: Session, acct: PaperAccount):
        self.db = db
        # The engine reads state it just wrote within a single step (pending
        # orders, positions), so it needs each query to flush first. Sessions
        # are created with autoflush=False, so enable it for this request.
        self.db.autoflush = True
        self.acct = acct
        self.cost = CostModel()
        self.slip = acct.slippage_pct
        self.panel = history.load_price_data(db)
        self.idx = {s: {d: i for i, d in enumerate(v["dates"])} for s, v in self.panel.items()}
        # symbol -> (token, exchange)
        self.meta: dict[str, tuple[str, str]] = {}
        for symbol, token, exch in db.execute(
            select(Candle.symbol, Candle.token, Candle.exchange).distinct()
        ).all():
            self.meta.setdefault(symbol, (token, exch))
        self.cal = [r[0] for r in db.execute(
            select(Candle.date).distinct().order_by(Candle.date)
        ).all()]
        self.cal_pos = {d: i for i, d in enumerate(self.cal)}

    # ── price helpers ────────────────────────────────────────────────
    def _open(self, symbol: str, date: str) -> float | None:
        i = self.idx.get(symbol, {}).get(date)
        if i is None:
            return None
        px = float(self.panel[symbol]["open"][i])
        return px if px > 0 else None

    def _close(self, symbol: str, date: str) -> float | None:
        i = self.idx.get(symbol, {}).get(date)
        if i is None:
            return None
        return float(self.panel[symbol]["close"][i])

    def _held_symbols(self) -> set[str]:
        held = {p.symbol for p in self.db.scalars(select(PaperPosition)).all()}
        held |= {o.symbol for o in self.db.scalars(select(PaperOrder)).all()}
        return held

    def _open_slots(self) -> int:
        n_pos = len(self.db.scalars(select(PaperPosition)).all())
        n_ord = len(self.db.scalars(select(PaperOrder)).all())
        return self.acct.max_positions - n_pos - n_ord

    # ── the three daily actions ──────────────────────────────────────
    def fill_pending(self, date: str) -> int:
        filled = 0
        held = {p.symbol for p in self.db.scalars(select(PaperPosition)).all()}
        n_open = len(held)
        slice_cap = self.acct.starting_capital / max(1, self.acct.max_positions)
        for o in self.db.scalars(select(PaperOrder)).all():
            self.db.delete(o)  # each pending order lives one step
            if n_open >= self.acct.max_positions or o.symbol in held:
                continue
            fill_open = self._open(o.symbol, date)
            if fill_open is None:
                continue
            fill = fill_open * (1 + self.slip)
            alloc = min(slice_cap, self.acct.cash)
            if alloc < MIN_ALLOC:
                continue
            qty = math.floor(alloc / fill)
            if qty <= 0:
                continue
            buy_value = qty * fill
            self.acct.cash -= buy_value
            self.db.add(
                PaperPosition(
                    symbol=o.symbol, token=o.token, exchange=o.exchange, qty=qty,
                    entry_price=fill, entry_date=date,
                    planned_exit_date=self._exit_date(date), buy_value=buy_value,
                )
            )
            held.add(o.symbol)
            n_open += 1
            filled += 1
        return filled

    def process_exits(self, date: str) -> int:
        exited = 0
        for pos in self.db.scalars(select(PaperPosition)).all():
            if pos.planned_exit_date > date:
                continue
            exit_open = self._open(pos.symbol, date)
            if exit_open is None:
                continue  # no bar today; carry to next step
            exit_fill = exit_open * (1 - self.slip)
            sell_value = pos.qty * exit_fill
            gross = (exit_fill - pos.entry_price) * pos.qty
            costs = self.cost.round_trip(pos.buy_value, sell_value)["total"]
            net = gross - costs
            self.acct.cash += sell_value - costs
            self.db.add(
                PaperTrade(
                    symbol=pos.symbol, qty=pos.qty, entry_date=pos.entry_date,
                    entry_price=round(pos.entry_price, 2), exit_date=date,
                    exit_price=round(exit_fill, 2), buy_value=round(pos.buy_value, 2),
                    gross_pnl=round(gross, 2), costs=round(costs, 2), net_pnl=round(net, 2),
                )
            )
            self.db.delete(pos)
            exited += 1
        return exited

    def scan(self, date: str) -> int:
        slots = self._open_slots()
        if slots <= 0:
            return 0
        held = self._held_symbols()
        lb, thr = self.acct.lookback, self.acct.threshold
        candidates: list[tuple[str, float]] = []
        for symbol, data in self.panel.items():
            if symbol in held:
                continue
            i = self.idx[symbol].get(date)
            if i is None or i < lb:
                continue
            close = data["close"]
            prev = close[i - lb]
            if prev <= 0:
                continue
            r = close[i] / prev - 1.0
            if r >= thr:
                candidates.append((symbol, r))
        candidates.sort(key=lambda x: -x[1])  # strongest momentum first
        created = 0
        for symbol, _r in candidates[:slots]:
            token, exch = self.meta.get(symbol, ("", ""))
            self.db.add(
                PaperOrder(symbol=symbol, token=token, exchange=exch, signal_date=date)
            )
            created += 1
        return created

    def record_equity(self, date: str) -> float:
        mtm = 0.0
        for pos in self.db.scalars(select(PaperPosition)).all():
            px = self._close(pos.symbol, date)
            mtm += pos.qty * (px if px is not None else pos.entry_price)
        equity = self.acct.cash + mtm
        self.db.add(PaperEquity(date=date, equity=round(equity, 2)))
        return equity

    def _exit_date(self, date: str) -> str:
        i = self.cal_pos.get(date, len(self.cal) - 1)
        return self.cal[min(i + self.acct.holding_days, len(self.cal) - 1)]

    # ── one trading day ──────────────────────────────────────────────
    def one_step(self) -> dict:
        as_of = self.acct.as_of_date
        if as_of is None:
            if not self.cal:
                return {"done": True, "date": None}
            d = self.cal[0]
            signaled = self.scan(d)
            self.acct.as_of_date = d
            self.record_equity(d)
            return {"date": d, "init": True, "filled": 0, "exited": 0, "signaled": signaled}

        i = self.cal_pos.get(as_of)
        if i is None or i + 1 >= len(self.cal):
            return {"done": True, "date": as_of}
        d = self.cal[i + 1]
        filled = self.fill_pending(d)
        exited = self.process_exits(d)
        signaled = self.scan(d)
        self.acct.as_of_date = d
        self.record_equity(d)
        return {"date": d, "filled": filled, "exited": exited, "signaled": signaled}


def step(db: Session, days: int = 1, to_end: bool = False) -> dict:
    acct = get_account(db)
    if acct is None:
        return {"error": "Paper account not initialized. Reset first."}
    if not db.scalar(select(Candle.id).limit(1)):
        return {"error": "No cached candles. Build the data cache (Backtest tab) first."}

    engine = _Engine(db, acct)
    events: list[dict] = []
    limit = 10_000 if to_end else max(1, days)
    for _ in range(limit):
        res = engine.one_step()
        events.append(res)
        if res.get("done"):
            break
    db.commit()
    return {"events": events[-1:], "steps": len(events), "state": state(db)}


def _downsample(rows: list[dict], max_points: int = 400) -> list[dict]:
    if len(rows) <= max_points:
        return rows
    k = math.ceil(len(rows) / max_points)
    out = rows[::k]
    if out[-1] is not rows[-1]:
        out.append(rows[-1])
    return out


def state(db: Session) -> dict:
    acct = get_account(db)
    if acct is None:
        return {"initialized": False}

    positions = db.scalars(select(PaperPosition).order_by(PaperPosition.entry_date)).all()
    orders = db.scalars(select(PaperOrder)).all()
    trades = db.scalars(select(PaperTrade).order_by(PaperTrade.exit_date)).all()
    equity_rows = db.scalars(select(PaperEquity).order_by(PaperEquity.date)).all()

    # latest close per held symbol for unrealized P&L / equity
    as_of = acct.as_of_date
    def last_close(symbol: str) -> float | None:
        row = db.scalars(
            select(Candle.close)
            .where(Candle.symbol == symbol, Candle.date <= (as_of or "9999"))
            .order_by(Candle.date.desc())
            .limit(1)
        ).first()
        return float(row) if row is not None else None

    pos_out = []
    unrealized = 0.0
    holdings_value = 0.0
    for p in positions:
        px = last_close(p.symbol)
        mkt = (px if px is not None else p.entry_price)
        upnl = (mkt - p.entry_price) * p.qty
        unrealized += upnl
        holdings_value += mkt * p.qty
        pos_out.append({
            "symbol": p.symbol, "qty": p.qty, "entry_price": round(p.entry_price, 2),
            "entry_date": p.entry_date, "planned_exit_date": p.planned_exit_date,
            "last_price": round(mkt, 2), "unrealized_pnl": round(upnl, 2),
        })

    realized = sum(t.net_pnl for t in trades)
    n = len(trades)
    wins = sum(1 for t in trades if t.net_pnl > 0)
    equity = acct.cash + holdings_value

    return {
        "initialized": True,
        "as_of_date": as_of,
        "config": {f: getattr(acct, f) for f in CONFIG_FIELDS},
        "starting_capital": acct.starting_capital,
        "cash": round(acct.cash, 2),
        "holdings_value": round(holdings_value, 2),
        "equity": round(equity, 2),
        "total_return": (equity / acct.starting_capital - 1.0) if acct.starting_capital else 0.0,
        "unrealized_pnl": round(unrealized, 2),
        "realized_pnl": round(realized, 2),
        "n_open": len(pos_out),
        "n_pending": len(orders),
        "n_trades": n,
        "win_rate": (wins / n) if n else 0.0,
        "positions": pos_out,
        "pending": [{"symbol": o.symbol, "signal_date": o.signal_date} for o in orders],
        "trades": [
            {"symbol": t.symbol, "entry_date": t.entry_date, "exit_date": t.exit_date,
             "qty": t.qty, "net_pnl": t.net_pnl, "ret_net": (t.net_pnl / t.buy_value) if t.buy_value else 0.0}
            for t in trades[-25:]
        ],
        "equity_curve": _downsample([{"date": e.date, "equity": e.equity} for e in equity_rows]),
    }
