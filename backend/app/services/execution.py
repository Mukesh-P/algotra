"""Order routing + the live-trading safety gate.

An order goes LIVE only when ALL of these hold:
  1. PAPER_TRADING=false in .env         (master switch; default true)
  2. live mode is armed                  (step 1: deliberate arm, in-memory)
  3. the order is individually confirmed (step 2: per-order confirm)
  4. it passes the guardrails            (value cap, daily cap, universe/exchange)
  5. the broker session is connected

If any is missing, the order is SIMULATED (paper) instead — never silently sent.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import live_state
from ..broker.angel import angel_client
from ..config import get_settings
from ..models import Candle, Instrument, OrderLog, PaperAccount

SIDES = ("BUY", "SELL")
ORDER_TYPES = ("MARKET", "LIMIT")


@dataclass
class Guardrails:
    max_order_value: float = 100_000.0   # ₹ per order
    max_orders_per_day: int = 20
    allowed_exchanges: tuple[str, ...] = ("NSE", "BSE")


GUARDRAILS = Guardrails()


def gate_status() -> dict:
    s = get_settings()
    connected = angel_client.status()["connected"]
    armed = live_state.is_armed()
    return {
        "paper_trading": s.paper_trading,
        "connected": connected,
        "armed": armed,
        "armed_seconds_left": live_state.seconds_left(),
        # Live orders possible only when the master switch is off.
        "can_arm": (not s.paper_trading) and connected,
        "live_ready": (not s.paper_trading) and connected and armed,
        "guardrails": asdict(GUARDRAILS),
    }


def arm(confirm_phrase: str) -> dict:
    """Step 1 of the gate. Requires PAPER_TRADING=false, a live connection, and
    the exact confirmation phrase."""
    s = get_settings()
    if s.paper_trading:
        return {"armed": False, "error": "PAPER_TRADING is true. Set it to false in .env and restart to enable live trading."}
    if confirm_phrase != "ENABLE LIVE TRADING":
        return {"armed": False, "error": "Confirmation phrase did not match."}
    if not angel_client.status()["connected"]:
        return {"armed": False, "error": "Not connected to Angel One. Connect first."}
    live_state.arm()
    return {"armed": True, **gate_status()}


def disarm() -> dict:
    live_state.disarm()
    return {"armed": False, **gate_status()}


def _last_close(db: Session, symbol: str, exchange: str) -> float | None:
    row = db.scalars(
        select(Candle.close)
        .where(Candle.symbol == symbol, Candle.exchange == exchange)
        .order_by(Candle.date.desc())
        .limit(1)
    ).first()
    return float(row) if row is not None else None


def _orders_today(db: Session, mode: str) -> int:
    start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    return db.scalar(
        select(func.count()).select_from(OrderLog).where(
            OrderLog.ts >= start, OrderLog.mode == mode, OrderLog.status != "REJECTED"
        )
    ) or 0


def _log(db: Session, **kw) -> OrderLog:
    entry = OrderLog(**kw)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


def _serialize(o: OrderLog) -> dict:
    return {
        "id": o.id, "ts": o.ts.isoformat(), "mode": o.mode, "symbol": o.symbol,
        "exchange": o.exchange, "side": o.side, "qty": o.qty, "order_type": o.order_type,
        "price": o.price, "status": o.status, "broker_order_id": o.broker_order_id,
        "message": o.message,
    }


def place_order(
    db: Session,
    *,
    symbol: str,
    exchange: str,
    side: str,
    qty: int,
    order_type: str = "MARKET",
    price: float | None = None,
    product: str = "DELIVERY",
    confirm: bool = False,
) -> dict:
    symbol = (symbol or "").strip().upper()
    exchange = (exchange or "").strip().upper()
    side = (side or "").strip().upper()
    order_type = (order_type or "MARKET").strip().upper()

    def reject(msg: str) -> dict:
        entry = _log(db, mode="live" if gate_status()["live_ready"] else "paper",
                     symbol=symbol, token="", exchange=exchange, side=side or "?",
                     qty=int(qty or 0), order_type=order_type, product=product,
                     price=float(price or 0), status="REJECTED", message=msg)
        return {"ok": False, "error": msg, "order": _serialize(entry)}

    # ── validation ───────────────────────────────────────────────────
    if side not in SIDES:
        return reject(f"Invalid side '{side}'.")
    if order_type not in ORDER_TYPES:
        return reject(f"Invalid order type '{order_type}'.")
    if exchange not in GUARDRAILS.allowed_exchanges:
        return reject(f"Exchange '{exchange}' not allowed (NSE/BSE only).")
    if not isinstance(qty, int) or qty <= 0:
        return reject("Quantity must be a positive integer.")

    inst = db.scalars(
        select(Instrument).where(Instrument.symbol == symbol, Instrument.exchange == exchange)
    ).first()
    if inst is None:
        return reject(f"{symbol} ({exchange}) is not in the tradable NSE/BSE universe.")

    if order_type == "LIMIT" and (not price or price <= 0):
        return reject("LIMIT orders need a positive price.")

    est_price = price if (price and price > 0) else _last_close(db, symbol, exchange)
    if est_price:
        value = est_price * qty
        if value > GUARDRAILS.max_order_value:
            return reject(
                f"Order value ₹{value:,.0f} exceeds the ₹{GUARDRAILS.max_order_value:,.0f} guardrail."
            )

    if not confirm:
        return reject("Order not confirmed (per-order confirmation is required).")

    gate = gate_status()
    go_live = gate["live_ready"]
    mode = "live" if go_live else "paper"

    if _orders_today(db, mode) >= GUARDRAILS.max_orders_per_day:
        return reject(f"Daily {mode} order cap ({GUARDRAILS.max_orders_per_day}) reached.")

    # ── route ────────────────────────────────────────────────────────
    if not go_live:
        entry = _log(db, mode="paper", symbol=symbol, token=inst.token, exchange=exchange,
                     side=side, qty=qty, order_type=order_type, product=product,
                     price=float(est_price or 0), status="SIMULATED",
                     message="Paper order (not sent to broker).")
        return {"ok": True, "mode": "paper", "order": _serialize(entry)}

    try:
        broker_id = angel_client.place_order(
            tradingsymbol=symbol, symboltoken=inst.token, exchange=exchange,
            transactiontype=side, quantity=qty, ordertype=order_type,
            producttype=product, price=float(price or 0),
        )
        entry = _log(db, mode="live", symbol=symbol, token=inst.token, exchange=exchange,
                     side=side, qty=qty, order_type=order_type, product=product,
                     price=float(price or 0), status="PLACED", broker_order_id=broker_id,
                     message="Live order placed.")
        return {"ok": True, "mode": "live", "order": _serialize(entry)}
    except Exception as exc:  # noqa: BLE001
        entry = _log(db, mode="live", symbol=symbol, token=inst.token, exchange=exchange,
                     side=side, qty=qty, order_type=order_type, product=product,
                     price=float(price or 0), status="REJECTED", message=f"Broker error: {exc}")
        return {"ok": False, "error": str(exc), "order": _serialize(entry)}


def recent_orders(db: Session, limit: int = 50) -> list[dict]:
    rows = db.scalars(select(OrderLog).order_by(OrderLog.ts.desc()).limit(limit)).all()
    return [_serialize(o) for o in rows]


def _live_config(db: Session) -> dict:
    """Reuse the paper account's validated config for sizing/thresholds; else defaults."""
    acct = db.get(PaperAccount, 1)
    if acct is not None:
        return {"lookback": acct.lookback, "threshold": acct.threshold,
                "capital": acct.starting_capital, "max_positions": acct.max_positions}
    return {"lookback": 15, "threshold": 0.30, "capital": 1_000_000.0, "max_positions": 10}


def live_signals(db: Session, limit: int = 50) -> dict:
    """Today's momentum suggestions from the latest cached bar. Suggestions only —
    each still has to be placed and confirmed manually."""
    import numpy as np

    from ..data import history

    cfg = _live_config(db)
    lb, thr = cfg["lookback"], cfg["threshold"]
    slice_cap = cfg["capital"] / max(1, cfg["max_positions"])

    meta = {s: (t, e) for s, t, e in db.execute(
        select(Candle.symbol, Candle.token, Candle.exchange).distinct()
    ).all()}

    panel = history.load_price_data(db)
    out = []
    for symbol, d in panel.items():
        close = np.asarray(d["close"], dtype=float)
        if len(close) < lb + 1:
            continue
        prev = close[-1 - lb]
        if prev <= 0:
            continue
        r = close[-1] / prev - 1.0
        if r >= thr:
            last = float(close[-1])
            token, exch = meta.get(symbol, ("", ""))
            out.append({
                "symbol": symbol, "token": token, "exchange": exch,
                "last_close": round(last, 2), "trailing_return": r,
                "suggested_qty": int(slice_cap // last) if last > 0 else 0,
                "as_of": d["dates"][-1],
            })
    out.sort(key=lambda x: -x["trailing_return"])
    return {"config": cfg, "signals": out[:limit], "count": len(out)}
