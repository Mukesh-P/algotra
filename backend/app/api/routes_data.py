import threading

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..database import SessionLocal, get_db
from ..services import scoring, updater

router = APIRouter(prefix="/data", tags=["data"])


@router.get("/status")
def status(db: Session = Depends(get_db)):
    """Cache freshness: last bar date, whether it's behind, update progress."""
    return updater.status(db)


@router.post("/refresh")
def refresh():
    """Kick a background candle refresh + rescore. Returns immediately; poll
    /data/status for progress."""
    if updater.STATUS["updating"]:
        return {"started": False, "message": "already updating"}

    def job() -> None:
        updater.update_recent_candles()   # owns its own session
        db = SessionLocal()
        try:
            scoring.refresh_all(db)
        finally:
            db.close()

    threading.Thread(target=job, daemon=True).start()
    return {"started": True, "message": "refreshing daily bars in the background…"}

