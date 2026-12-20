from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session

from ..data import history
from ..database import get_db
from ..services import instruments as inst_svc
from ..services import screening
from ..strategy.backtest import BacktestParams, run_backtest
from ..strategy.costs import CostModel

router = APIRouter(prefix="/backtest", tags=["backtest"])


@router.get("/presets")
def presets():
    return {
        "presets": [
            {
                "key": "momentum_long",
                "label": "Momentum — buy +30%/15d (tradable)",
                "direction": "up",
                "side": "long",
                "executable": True,
            },
            {
                "key": "reversion_short",
                "label": "Reversion — fade +30%/15d (research only)",
                "direction": "up",
                "side": "short",
                "executable": False,
            },
            {
                "key": "bounce_long",
                "label": "Bounce — buy -30%/15d (tradable)",
                "direction": "down",
                "side": "long",
                "executable": True,
            },
        ],
        "defaults": {
            "lookback": 15,
            "threshold": 0.30,
            "holding_days": 15,
            "capital": 1_000_000,
            "max_positions": 10,
            "slippage_pct": 0.001,
        },
        "default_cost": CostModel().to_dict(),
    }


@router.get("/data/status")
def data_status(db: Session = Depends(get_db)):
    return history.cache_status(db)


@router.post("/data/build")
def data_build(payload: dict = Body(default={}), db: Session = Depends(get_db)):
    """Fetch daily candles into the local cache. Rate-limited; keep `limit`
    modest from the UI (or use scripts/build_cache.py for large builds)."""
    limit = int(payload.get("limit", 100))
    years = float(payload.get("years", 3))
    exchange = payload.get("exchange")  # optional 'NSE' / 'BSE'

    universe = inst_svc.tradable_universe(db)
    if exchange:
        universe = [i for i in universe if i.exchange == exchange]
    if not universe:
        return {"error": "Instrument universe is empty. Refresh the scrip master first."}
    return history.build_cache(db, universe, years=years, max_symbols=limit)


@router.get("/screen/status")
def screen_status(db: Session = Depends(get_db)):
    return screening.status(db)


@router.post("/run")
def run(payload: dict = Body(default={}), db: Session = Depends(get_db)):
    params = BacktestParams.from_dict(payload)
    price_data = history.load_price_data(db)
    if not price_data:
        return {"error": "No cached candles. Build the data cache first."}

    note = None
    if payload.get("use_screen"):
        allowed = screening.screened_symbols(
            db,
            min_promoter=payload.get("min_promoter"),
            min_fii=payload.get("min_fii"),
            min_dii=payload.get("min_dii"),
        )
        if allowed is None:
            note = "No screened universe imported yet — screen not applied. Import a Screener.in export first."
        else:
            price_data = {s: d for s, d in price_data.items() if s in allowed}
            note = f"Restricted to {len(price_data)} screened symbols (of {len(allowed)} in screen)."
            if not price_data:
                return {"error": "None of the screened symbols are in the data cache. "
                                 "Build the cache for those symbols first.", "note": note}

    result = run_backtest(price_data, params)
    if note:
        result["note"] = note
    return result
