"""Real Angel One holdings dashboard + averaging-down engine.

⚠️  Averaging down (buying more as a stock falls) is a martingale — high risk of
compounding losses on a genuinely failing stock. This engine only DETECTS the
triggers and computes the add + cash needed; a real order is placed only when the
user confirms it AND the live safety gate is open (see services/execution.py).

Rules:
  - At −50% from average buy price: recommend adding 50% of the invested amount.
  - At −80%: recommend adding 30% of the invested amount.
  - Each tranche fires at most once per down-leg; it re-arms only when the
    position returns to profit (so a stock stuck at −50% won't be bought daily).
  - If available cash < what's needed, nothing proceeds and a shortfall is shown.
"""

from __future__ import annotations

import math

from sqlalchemy.orm import Session

from ..broker.angel import angel_client
from ..models import AveragingState

LEVELS = [
    {"level": 50, "trigger": -0.50, "add_frac": 0.50},
    {"level": 80, "trigger": -0.80, "add_frac": 0.30},
]


def _state(db: Session, symbol: str) -> AveragingState:
    st = db.get(AveragingState, symbol)
    if st is None:
        st = AveragingState(symbol=symbol, fired_50=False, fired_80=False)
        db.add(st)
    return st


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def portfolio(db: Session) -> dict:
    status = angel_client.status()
    if not status.get("connected"):
        return {"connected": False, "message": "Connect to Angel One to load your holdings.",
                "holdings": [], "recommendations": [], "cash": None}

    try:
        raw = angel_client.get_holdings()
        funds = angel_client.get_funds()
    except Exception as exc:  # noqa: BLE001
        return {"connected": True, "error": str(exc), "holdings": [], "recommendations": [], "cash": None}

    cash = _num(funds.get("availablecash") or funds.get("net") or 0)

    holdings, recommendations = [], []
    total_needed = 0.0
    for h in raw:
        symbol = h.get("tradingsymbol") or ""
        exchange = h.get("exchange") or "NSE"
        # total owned = settled + T1 (recently bought, not yet settled)
        qty = int(_num(h.get("quantity")) + _num(h.get("t1quantity")))
        avg = _num(h.get("averageprice"))
        ltp = _num(h.get("ltp")) or _num(h.get("close"))  # fall back to prev close
        if qty <= 0 or avg <= 0 or ltp <= 0:
            continue
        invested = avg * qty
        current = ltp * qty
        pnl = current - invested
        pnl_pct = ltp / avg - 1.0

        st = _state(db, symbol)
        # Re-arm both tranches once back in profit.
        if pnl_pct > 0 and (st.fired_50 or st.fired_80):
            st.fired_50 = False
            st.fired_80 = False

        triggers = []
        for lv in LEVELS:
            fired = st.fired_80 if lv["level"] == 80 else st.fired_50
            if pnl_pct <= lv["trigger"] and not fired:
                add_amount = lv["add_frac"] * invested
                add_qty = math.floor(add_amount / ltp) if ltp > 0 else 0
                if add_qty <= 0:
                    continue
                cash_needed = add_qty * ltp
                total_needed += cash_needed
                rec = {"symbol": symbol, "exchange": exchange, "level": lv["level"],
                       "add_qty": add_qty, "price": round(ltp, 2),
                       "cash_needed": round(cash_needed, 2), "add_frac": lv["add_frac"]}
                triggers.append(rec)
                recommendations.append(rec)

        holdings.append({
            "symbol": symbol, "exchange": exchange, "qty": qty,
            "avg_price": round(avg, 2), "ltp": round(ltp, 2),
            "invested": round(invested, 2), "current_value": round(current, 2),
            "pnl": round(pnl, 2), "pnl_pct": pnl_pct,
            "triggers": triggers,
        })

    db.commit()
    total_needed = round(total_needed, 2)
    shortfall = round(max(0.0, total_needed - cash), 2)
    return {
        "connected": True,
        "cash": round(cash, 2),
        "holdings": holdings,
        "recommendations": recommendations,
        "total_cash_needed": total_needed,
        "sufficient_cash": cash >= total_needed,
        "shortfall": shortfall,
    }


def confirm_average(db: Session, symbol: str, level: int) -> dict:
    """Place a confirmed averaging buy through the order gate, then mark the
    tranche fired. Real execution still requires the live gate to be armed."""
    from . import execution

    port = portfolio(db)
    if not port.get("connected"):
        return {"ok": False, "error": "Not connected to Angel One."}
    rec = next((r for r in port["recommendations"] if r["symbol"] == symbol and r["level"] == level), None)
    if rec is None:
        return {"ok": False, "error": "No active averaging trigger for this stock/level."}
    if port["cash"] < rec["cash_needed"]:
        return {"ok": False, "error": f"Insufficient cash — need ₹{rec['cash_needed']:,.0f}, "
                                      f"have ₹{port['cash']:,.0f}."}

    result = execution.place_order(
        db, symbol=symbol, exchange=rec["exchange"], side="BUY",
        qty=rec["add_qty"], order_type="MARKET", confirm=True,
    )
    if result.get("ok"):
        st = _state(db, symbol)
        if level == 80:
            st.fired_80 = True
        else:
            st.fired_50 = True
        db.commit()
    return result
