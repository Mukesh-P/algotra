from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..broker.angel import angel_client
from ..data import history
from ..database import get_db
from ..services import execution
from ..services import instruments as inst_svc
from ..services import paper

router = APIRouter(tags=["overview"])

_PAPER_KEYS = (
    "as_of_date", "starting_capital", "equity", "total_return", "realized_pnl",
    "unrealized_pnl", "n_open", "n_pending", "n_trades", "win_rate",
)


@router.get("/overview")
def overview(db: Session = Depends(get_db)):
    """One aggregated call powering the home dashboard."""
    p = paper.state(db)
    paper_summary = None
    if p.get("initialized"):
        paper_summary = {k: p.get(k) for k in _PAPER_KEYS}
        paper_summary["equity_curve"] = p.get("equity_curve", [])

    return {
        "broker": angel_client.status(),
        "universe": inst_svc.summary(db),
        "data": history.cache_status(db),
        "paper": paper_summary,
        "live": execution.gate_status(),
        "orders": execution.recent_orders(db, limit=6),
    }
