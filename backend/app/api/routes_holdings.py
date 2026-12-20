from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session

from ..database import get_db
from ..services import holdings

router = APIRouter(prefix="/holdings", tags=["holdings"])


@router.get("/portfolio")
def portfolio(db: Session = Depends(get_db)):
    """Real Angel holdings + cash + averaging-down recommendations."""
    return holdings.portfolio(db)


@router.post("/average")
def average(payload: dict = Body(default={}), db: Session = Depends(get_db)):
    """Confirm an averaging-down buy (routes through the order safety gate)."""
    return holdings.confirm_average(db, payload.get("symbol", ""), int(payload.get("level", 0)))
