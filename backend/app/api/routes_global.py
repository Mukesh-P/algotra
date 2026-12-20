from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..data.global_universe import GLOBAL_GROUPS
from ..database import get_db
from ..services import global_scanner

router = APIRouter(prefix="/global", tags=["global"])


@router.get("/scores")
def scores(
    limit: int = 200,
    group: str | None = None,
    q: str | None = None,
    db: Session = Depends(get_db),
):
    """US universe (energy · large-cap · index/ETF), technically scored 0–100.
    Filter by group, or search by ticker. No fundamentals (US isn't on Screener)."""
    data = global_scanner.get_global(db)
    rows = data["rows"]
    if group and group in GLOBAL_GROUPS:
        rows = [r for r in rows if r["group"] == group]
    if q:
        qu = q.strip().upper()
        rows = [r for r in rows if qu in r["symbol"]]
    return {
        "count": len(rows),
        "market_ok": data["market_ok"],   # S&P 500 above its 200-EMA?
        "groups": list(GLOBAL_GROUPS.keys()),
        "rows": rows[:limit],
    }
