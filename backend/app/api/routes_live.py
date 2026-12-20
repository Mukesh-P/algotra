from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..services import execution

router = APIRouter(prefix="/live", tags=["live"])


class OrderIn(BaseModel):
    symbol: str
    exchange: str = "NSE"
    side: str                      # BUY | SELL
    qty: int
    order_type: str = "MARKET"     # MARKET | LIMIT
    price: float | None = None
    product: str = "DELIVERY"
    confirm: bool = False          # step 2 of the gate


@router.get("/status")
def status():
    return execution.gate_status()


@router.post("/arm")
def arm(payload: dict = Body(default={})):
    """Step 1 of the two-step gate. Body: {confirm: 'ENABLE LIVE TRADING'}."""
    return execution.arm((payload or {}).get("confirm", ""))


@router.post("/disarm")
def disarm():
    """Kill switch — immediately return to simulated-only."""
    return execution.disarm()


@router.get("/signals")
def signals(limit: int = 50, db: Session = Depends(get_db)):
    return execution.live_signals(db, limit=limit)


@router.post("/order")
def order(body: OrderIn, db: Session = Depends(get_db)):
    return execution.place_order(
        db,
        symbol=body.symbol,
        exchange=body.exchange,
        side=body.side,
        qty=body.qty,
        order_type=body.order_type,
        price=body.price,
        product=body.product,
        confirm=body.confirm,
    )


@router.get("/orders")
def orders(limit: int = 50, db: Session = Depends(get_db)):
    return execution.recent_orders(db, limit=limit)
