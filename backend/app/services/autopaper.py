"""Scanner-driven PAPER position manager.

Buy a stock from the Scanner; it's held while it stays healthy and auto-sold when
any exit rule trips. Everything is SIMULATED at the latest cached price — no
broker orders, ever.

Entry gate (buy): only in a healthy market — NIFTY must be above its 200-EMA.
Exit ladder (manage), sell if ANY fires:
  • Stop-loss     — position down >= 8%
  • Trend break   — price closes below its 50-EMA, or ADX collapses below 20
  • Score decay   — Final score drops into 'bad' (< 50)
After an exit, manage() suggests the current top buy-grade name as a replacement.

Honest note: none of these guarantee "no loss." They're built from past prices
and lag — by the time a rule reads 'bad', the drop has usually already happened.
They cap how long you hold a deteriorating stock; they don't prevent the loss.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ScannerPosition
from . import hybrid, scoring

# Exit ladder thresholds (Final score is 0–100, so these differ from the
# momentum model's 100-centered levels).
STOP_LOSS_PCT = -0.08   # hard stop: down 8%
EXIT_SCORE = 50.0       # Final score below this = 'bad' (trend/quality gone)
EXIT_ADX = 20.0         # ADX under this = trend has died


def _score_lookup(db: Session) -> dict[str, dict]:
    # Paper engine trades on the Final (all-factor) model.
    return {r["symbol"]: r for r in scoring.compute_scores(db, score_mode="hybrid")}


def _exit_reason(p: ScannerPosition, info: dict | None) -> str | None:
    """Return the exit rule that trips first, or None to keep holding."""
    if info is None:
        return None
    ret = (info["price"] / p.entry_price - 1.0) if p.entry_price else 0.0
    if ret <= STOP_LOSS_PCT:
        return f"stop-loss {ret * 100:.1f}% <= {STOP_LOSS_PCT * 100:.0f}%"
    if info.get("below_ema50"):
        return "trend break (price below 50-EMA)"
    adx = info.get("adx")
    if adx is not None and adx < EXIT_ADX:
        return f"trend faded (ADX {adx:.0f} < {EXIT_ADX:.0f})"
    if info["score"] < EXIT_SCORE:
        return f"score {info['score']} < {EXIT_SCORE:g} (weak)"
    return None


def suggested_qty(price: float, budget: float = 10_000.0) -> int:
    return max(1, int(budget // price)) if price > 0 else 0


def _serialize(p: ScannerPosition, info: dict | None) -> dict:
    cur_price = info["price"] if info else p.entry_price
    cur_score = info["score"] if info else None
    pnl = (cur_price - p.entry_price) * p.qty
    return {
        "id": p.id,
        "symbol": p.symbol,
        "qty": p.qty,
        "entry_price": round(p.entry_price, 2),
        "entry_score": p.entry_score,
        "current_price": round(cur_price, 2),
        "current_score": cur_score,
        "verdict": (info.get("verdict") if info else None) or "unknown",
        "exit_signal": _exit_reason(p, info),  # non-null = an exit rule is armed
        "pnl": round(pnl, 2),
        "ret_pct": (cur_price / p.entry_price - 1.0) if p.entry_price else 0.0,
        "entry_at": p.entry_at.isoformat(),
    }


def buy(db: Session, symbol: str, qty: int, force: bool = False) -> dict:
    symbol = (symbol or "").strip().upper()
    if not symbol.endswith("-EQ") and "-" not in symbol:
        symbol = f"{symbol}-EQ"
    if qty <= 0:
        return {"ok": False, "error": "Quantity must be positive."}
    # Market-regime gate: no new longs while NIFTY is below its 200-EMA.
    if not force and not hybrid.market_ok():
        return {"ok": False, "market_blocked": True,
                "error": "Market is risk-off (NIFTY below its 200-EMA). New buys "
                         "are blocked — confirm to override."}
    info = _score_lookup(db).get(symbol)
    if info is None:
        return {"ok": False, "error": f"{symbol} isn't scored yet (needs cached data)."}
    pos = ScannerPosition(symbol=symbol, qty=qty, entry_price=info["price"],
                          entry_score=info["score"], status="open")
    db.add(pos)
    db.commit()
    db.refresh(pos)
    return {"ok": True, "position": _serialize(pos, info)}


def positions(db: Session) -> dict:
    lut = _score_lookup(db)
    open_rows = db.scalars(
        select(ScannerPosition).where(ScannerPosition.status == "open").order_by(ScannerPosition.entry_at)
    ).all()
    open_out = [_serialize(p, lut.get(p.symbol)) for p in open_rows]

    closed_rows = db.scalars(
        select(ScannerPosition).where(ScannerPosition.status == "closed")
        .order_by(ScannerPosition.exit_at.desc()).limit(20)
    ).all()
    closed_out = [{
        "id": p.id, "symbol": p.symbol, "qty": p.qty,
        "entry_price": round(p.entry_price, 2), "exit_price": round(p.exit_price or 0, 2),
        "pnl": round(p.pnl or 0, 2), "exit_reason": p.exit_reason,
        "exit_at": p.exit_at.isoformat() if p.exit_at else None,
    } for p in closed_rows]

    unreal = sum(o["pnl"] for o in open_out)
    real = sum(c["pnl"] for c in closed_out)
    return {
        "open": open_out,
        "closed": closed_out,
        "unrealized_pnl": round(unreal, 2),
        "realized_pnl": round(real, 2),
        "n_open": len(open_out),
        "market_ok": hybrid.market_ok(),  # False = NIFTY below 200-EMA (risk-off)
    }


def _close(db: Session, p: ScannerPosition, info: dict | None, reason: str) -> None:
    cur_price = info["price"] if info else p.entry_price
    cur_score = info["score"] if info else None
    p.status = "closed"
    p.exit_price = cur_price
    p.exit_score = cur_score
    p.exit_at = datetime.utcnow()
    p.pnl = (cur_price - p.entry_price) * p.qty
    p.exit_reason = reason


def _replacement(db: Session, lut: dict, held: set[str]) -> dict | None:
    """Top buy-grade name (Final score, ★ or verdict 'good') not already held —
    O'Neil-style 'sell the laggard, rotate into leadership'."""
    ranked = sorted(lut.values(), key=lambda r: -r["score"])
    for r in ranked:
        if r["symbol"] in held:
            continue
        if r.get("verdict") == "good" or r.get("recommended"):
            return {"symbol": r["symbol"], "score": r["score"], "price": r["price"],
                    "recommended": bool(r.get("recommended"))}
    return None


def manage(db: Session) -> dict:
    """Auto-exit ladder: stop-loss, trend break (below 50-EMA / ADX<20), or Final
    score decay. Suggests a replacement after any exit."""
    lut = _score_lookup(db)
    open_rows = db.scalars(select(ScannerPosition).where(ScannerPosition.status == "open")).all()
    held = {p.symbol for p in open_rows}
    closed = []
    for p in open_rows:
        info = lut.get(p.symbol)
        reason = _exit_reason(p, info)
        if reason is not None:
            _close(db, p, info, reason=reason)
            held.discard(p.symbol)
            closed.append({"symbol": p.symbol, "pnl": round(p.pnl or 0, 2),
                           "score": info["score"] if info else None, "reason": reason})
    if closed:
        db.commit()
    return {"closed": closed,
            "replacement": _replacement(db, lut, held) if closed else None,
            "market_ok": hybrid.market_ok()}


def sell(db: Session, position_id: int) -> dict:
    p = db.get(ScannerPosition, position_id)
    if p is None or p.status != "open":
        return {"ok": False, "error": "Position not found or already closed."}
    info = _score_lookup(db).get(p.symbol)
    _close(db, p, info, reason="manual sell")
    db.commit()
    return {"ok": True, "pnl": round(p.pnl or 0, 2)}
