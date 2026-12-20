from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session

from ..database import get_db
from ..services import autopaper, describe as describe_svc, scoring, screening, signal_backtest

router = APIRouter(prefix="/scanner", tags=["scanner"])


@router.get("/scores")
def scores(
    limit: int = 100,
    min_price: float | None = None,
    max_price: float | None = None,
    max_pe: float | None = None,
    min_inst: float | None = None,
    strategy: str | None = None,
    score: str = "momentum",
    live: bool = False,
    quality: bool = False,
    q: str | None = None,
    db: Session = Depends(get_db),
):
    """Ranked leaderboard. Filters: price range, max P/E, min FII-or-DII %, named
    strategy (A/B/C), quality=1 (ROE≥15 + zero pledge + strong ownership — the
    screen that beat NIFTY out-of-sample). q=<text> searches ticker/company name
    across the whole universe. score=hybrid uses the Final model."""
    ranked = scoring.compute_scores(db, min_price=min_price, max_price=max_price,
                                    max_pe=max_pe, min_inst=min_inst, strategy=strategy,
                                    score_mode=score, live=live, quality_only=quality, query=q)
    pe_loaded = len(screening.pe_map(db))
    # Live prices only actually apply when the user asked AND Angel is connected;
    # otherwise the price column is the last cached daily close.
    from ..broker.angel import angel_client
    live_applied = bool(live and angel_client.status().get("connected"))
    rows = ranked[:limit]
    # Ace-investor holdings badge — this is the full universe, so far more of the
    # scraped holdings overlap here than on Tragent's large-cap board.
    from ..services import ace_investors
    hmap = ace_investors.holders_map(db)
    for r in rows:
        r["ace_investors"] = ace_investors.holders_for(r.get("symbol", ""), hmap)
    return {
        "count": len(ranked),
        "scored_from": "cached daily candles",
        "good_score": scoring.GOOD_SCORE,
        "exit_score": scoring.EXIT_SCORE,
        "pe_loaded": pe_loaded,
        "live_applied": live_applied,
        "rows": rows,
    }


@router.get("/describe")
def describe(symbol: str, db: Session = Depends(get_db)):
    """Company profile + ownership + ratios + price-history chart for one stock."""
    return describe_svc.describe(db, symbol)


@router.get("/news")
def news(symbol: str, name: str | None = None) -> dict:
    """Live News-Intelligence (NIS) for one stock — freshest material headline
    from the last 7 days, recency-decayed so stale news scores ~0. On-demand,
    cached ~10 min. Free source (Google News); fail-open."""
    from ..services import news_intel

    return news_intel.for_symbol(symbol, name)


@router.post("/buy")
def buy(payload: dict = Body(default={}), db: Session = Depends(get_db)):
    """Open a PAPER position from the Scanner."""
    return autopaper.buy(db, payload.get("symbol", ""), int(payload.get("qty", 0)),
                         force=bool(payload.get("force", False)))


@router.get("/positions")
def positions(db: Session = Depends(get_db)):
    return autopaper.positions(db)


@router.post("/manage")
def manage(db: Session = Depends(get_db)):
    """Auto-sell any open position whose score has gone 'bad'."""
    return autopaper.manage(db)


@router.post("/sell")
def sell(payload: dict = Body(default={}), db: Session = Depends(get_db)):
    return autopaper.sell(db, int(payload.get("id", 0)))


@router.post("/backtest")
def backtest(payload: dict = Body(default={}), db: Session = Depends(get_db)):
    """Honest test of the score signal: hold top-N, rotate, realistic costs."""
    return signal_backtest.backtest_signal(
        db,
        top_n=int(payload.get("top_n", 15)),
        rebalance_days=int(payload.get("rebalance_days", 21)),
        min_price=payload.get("min_price"),
        max_price=payload.get("max_price"),
        slippage_mode=payload.get("slippage_mode", "tiered"),
    )


@router.get("/tragent")
def tragent_status() -> dict:
    """Is the Tragent research overlay connected, and what is it doing?"""
    from ..services import tragent

    return tragent.status()


@router.get("/tragent/scores")
def tragent_scores(
    limit: int = 100,
    min_price: float | None = None,
    max_price: float | None = None,
    q: str | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """The universe **as the Tragent agent ranks it** — a separate, read-only
    board from the plain Scanner. Stocks are scored by Algotra's **Final**
    all-factor formula (not momentum), filtered to the ones Tragent has a sector
    view on, and ranked by that Final score. Tragent's macro stance rides along
    as context. Two badges: ★ = held by a tracked ace investor; ⚡ = a
    pre-breakout coil that is now breaking its consolidation high. Read-only —
    never feeds autopaper.
    """
    from ..services import ace_investors, prebreakout, tragent

    rows = scoring.compute_scores(
        db, min_price=min_price, max_price=max_price,
        score_mode="hybrid", query=q, tragent_view=True,   # Algotra Final score
    )
    # Only stocks Tragent covers — an unmapped symbol has no view.
    rows = [r for r in rows if r.get("tragent_sector")]

    # Breakout trigger — in the pre-breakout coil list (Primed/Coiling) AND now
    # breaking its 20-day consolidation high (dist_high_pct ≥ ~0). Reads the
    # background-warmed cache only; never computes the heavy scan in-request.
    coil = {c["symbol"]: c for c in prebreakout.get_prebreakout()}
    hmap = ace_investors.holders_map(db)   # ace-investor holdings (empty until populated)
    for r in rows:
        c = coil.get(r["symbol"])
        r["breakout_trigger"] = bool(
            c and c.get("setup") in ("Primed", "Coiling")
            and c.get("dist_high_pct") is not None and c["dist_high_pct"] >= -1.0)
        r["pb_setup"] = c.get("setup") if c else None
        r["pb_dist_high_pct"] = c.get("dist_high_pct") if c else None
        r["ace_investors"] = ace_investors.holders_for(r["symbol"], hmap)

    rows.sort(key=lambda r: -r.get("score", 0.0))   # rank by Algotra's Final score
    for rank, r in enumerate(rows, 1):
        r["rank"] = rank
    return {"count": len(rows), "rows": rows[:limit],
            "status": tragent.status(), "ace_status": ace_investors.status(db)}


@router.post("/tragent/ace/refresh")
def ace_refresh() -> dict:
    """Re-scrape ace-investor holdings from Finology in the background (~20s).
    Returns immediately; the ★ badge updates once the scrape finishes."""
    import threading

    from ..database import SessionLocal
    from ..services import ace_investors

    def run() -> None:
        db = SessionLocal()
        try:
            ace_investors.refresh_from_source(db)
        except Exception:  # noqa: BLE001
            pass
        finally:
            db.close()

    threading.Thread(target=run, daemon=True).start()
    return {"status": "refreshing",
            "note": "ace-investor holdings re-scraping in the background (~20s)"}


@router.post("/tragent/refresh")
def tragent_refresh() -> dict:
    """Force a re-pull of Tragent's overlay, bypassing the cache."""
    from ..services import tragent

    tragent.fetch_overlay(force=True)
    return tragent.status()
