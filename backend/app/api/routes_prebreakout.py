from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..database import get_db
from ..services import prebreakout

router = APIRouter(prefix="/prebreakout", tags=["prebreakout"])


@router.get("/scores")
def scores(
    limit: int = 200,
    q: str | None = None,
    min_score: float = 0,
    min_price: float | None = None,
    max_price: float | None = None,
    db: Session = Depends(get_db),
):
    """Low-volatility consolidation watchlist. Filter by ticker search, minimum
    score, or a price range (₹)."""
    rows = prebreakout.get_prebreakout()
    if q:
        qu = q.strip().upper()
        rows = [r for r in rows if qu in r["symbol"]]
    if min_score:
        rows = [r for r in rows if r["score"] >= min_score]
    if min_price:
        rows = [r for r in rows if r["price"] >= min_price]
    if max_price:
        rows = [r for r in rows if r["price"] <= max_price]
    return {"count": len(rows), "rows": rows[:limit]}
