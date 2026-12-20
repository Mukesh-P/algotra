"""Standalone daily data refresh — run by the launchd scheduler (or by hand).

Updates the candle cache to the latest daily bars, straight into SQLite. Works whether or not the app is running: if the server is up, its
3-minute score loop picks up the fresh candles automatically; if it's down, the
data is already current the next time you launch it.

    cd backend && .venv/bin/python -m scripts.daily_update
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.database import init_db
from app.services import updater


def _maybe_refresh_ace() -> None:
    """Re-scrape ace-investor holdings at most weekly — they barely move
    intra-quarter, so a daily scrape would just hammer the source."""
    from sqlalchemy import func, select

    from app.database import SessionLocal
    from app.models import AceHolding
    from app.services import ace_investors

    db = SessionLocal()
    try:
        newest = db.scalar(select(func.max(AceHolding.updated_at)))
        if newest is None or (datetime.utcnow() - newest) > timedelta(days=7):
            res = ace_investors.refresh_from_source(db)
            print(f"  ace holdings refreshed: {res['written']} rows / "
                  f"{res['investors_populated']} investors", flush=True)
        else:
            print("  ace holdings fresh (<7d) — skipped", flush=True)
    except Exception as exc:  # noqa: BLE001 — never let this break the data update
        print(f"  ace refresh skipped: {type(exc).__name__}", flush=True)
    finally:
        db.close()


def main() -> None:
    init_db()
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    res = updater.update_recent_candles()   # owns its own DB session
    print(f"[{stamp}] daily_update: {res}", flush=True)
    _maybe_refresh_ace()

if __name__ == "__main__":
    main()
