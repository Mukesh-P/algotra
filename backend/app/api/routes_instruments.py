from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..services import instruments as svc

router = APIRouter(prefix="/instruments", tags=["instruments"])


def _serialize(r) -> dict:
    return {
        "token": r.token,
        "symbol": r.symbol,
        "name": r.name,
        "exchange": r.exchange,
        "lot_size": r.lot_size,
        "tick_size": r.tick_size,
    }


@router.get("/summary")
def summary(db: Session = Depends(get_db)):
    return svc.summary(db)


@router.post("/refresh")
def refresh(db: Session = Depends(get_db)):
    """Download the Angel One scrip master and rebuild the NSE/BSE equity universe."""
    return svc.refresh_instruments(db)


@router.get("/search")
def search(
    q: str = Query("", description="Prefix match on company name or symbol"),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    return [_serialize(r) for r in svc.search(db, q, limit)]


@router.get("/universe")
def universe(
    limit: int | None = Query(None, ge=1),
    db: Session = Depends(get_db),
):
    """Deduped tradable universe (one listing per company, NSE preferred)."""
    rows = svc.tradable_universe(db, limit)
    return {"count": len(rows), "instruments": [_serialize(r) for r in rows]}
