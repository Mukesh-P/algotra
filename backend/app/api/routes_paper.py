from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session

from ..database import get_db
from ..services import paper

router = APIRouter(prefix="/paper", tags=["paper"])


@router.get("/state")
def state(db: Session = Depends(get_db)):
    return paper.state(db)


@router.post("/reset")
def reset(payload: dict = Body(default={}), db: Session = Depends(get_db)):
    """(Re)initialize the paper account and clear all simulated history."""
    return paper.reset(db, payload or {})


@router.post("/step")
def step(payload: dict = Body(default={}), db: Session = Depends(get_db)):
    """Advance the simulation. {days: N} or {to_end: true}."""
    to_end = bool(payload.get("to_end", False))
    days = int(payload.get("days", 1))
    return paper.step(db, days=days, to_end=to_end)
