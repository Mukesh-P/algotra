"""Instrument universe: refresh from scrip master, summarize, search, and
build the deduplicated tradable universe."""

from __future__ import annotations

from datetime import date

from sqlalchemy import delete, distinct, func, or_, select
from sqlalchemy.orm import Session

from ..broker.scrip_master import fetch_equity_instruments
from ..models import Instrument, InstrumentMeta


#: A real NSE+BSE cash-equity master has ~15k rows. Anything far below that is a
#: truncated/failed download — refuse it rather than wipe the universe.
MIN_SANE_ROWS = 5000


def refresh_instruments(db: Session) -> dict:
    """Download the scrip master, filter to NSE/BSE equity, and replace the
    stored NSE/BSE universe. US instruments (registered by build_global.py, not
    in Angel's master) are left alone. Listings never seen before get an
    InstrumentMeta row stamped with today's date. Returns the new summary plus
    `new_listings`."""
    rows = fetch_equity_instruments()
    if len(rows) < MIN_SANE_ROWS:
        raise RuntimeError(f"scrip master looks truncated ({len(rows)} rows) — kept the old list")

    db.execute(delete(Instrument).where(Instrument.exchange.in_(("NSE", "BSE"))))
    db.bulk_save_objects(
        [
            Instrument(
                token=r["token"],
                symbol=r["symbol"],
                name=r["name"],
                exchange=r["exchange"],
                lot_size=r["lot_size"],
                tick_size=r["tick_size"],
            )
            for r in rows
        ]
    )
    db.commit()

    known = set(db.execute(select(InstrumentMeta.token, InstrumentMeta.exchange)).all())
    # First run ever: everything is "known" — don't report 15k new listings.
    baseline = not known
    today = date.today().isoformat()
    new = []
    for r in rows:
        if (r["token"], r["exchange"]) in known:
            continue
        db.add(InstrumentMeta(token=r["token"], exchange=r["exchange"], symbol=r["symbol"],
                              first_seen=None if baseline else today))
        if not baseline:
            new.append(r["symbol"] if r["exchange"] == "NSE" else f'{r["symbol"]} (BSE)')
    db.commit()
    return {**summary(db), "new_listings": new}


def summary(db: Session) -> dict:
    total = db.scalar(select(func.count()).select_from(Instrument)) or 0
    nse = (
        db.scalar(
            select(func.count()).select_from(Instrument).where(Instrument.exchange == "NSE")
        )
        or 0
    )
    bse = (
        db.scalar(
            select(func.count()).select_from(Instrument).where(Instrument.exchange == "BSE")
        )
        or 0
    )
    # Deduped tradable universe = distinct company names (a name listed on both
    # exchanges counts once; we trade the more-liquid listing, see below).
    universe = db.scalar(select(func.count(distinct(Instrument.name)))) or 0
    return {"total": total, "nse": nse, "bse": bse, "universe": universe}


def search(db: Session, q: str, limit: int = 50) -> list[Instrument]:
    q = (q or "").strip().upper()
    stmt = select(Instrument)
    if q:
        stmt = stmt.where(
            or_(Instrument.name.like(f"{q}%"), Instrument.symbol.like(f"{q}%"))
        )
    stmt = stmt.order_by(Instrument.name, Instrument.exchange).limit(limit)
    return list(db.scalars(stmt).all())


def tradable_universe(db: Session, limit: int | None = None) -> list[Instrument]:
    """One instrument per company name. When a name trades on both NSE and BSE
    we keep the NSE listing as the more-liquid default (Phase 2 can refine this
    using actual traded value)."""
    rows = db.scalars(
        select(Instrument).order_by(Instrument.name, Instrument.exchange)
    ).all()

    picked: dict[str, Instrument] = {}
    for r in rows:
        current = picked.get(r.name)
        if current is None or (r.exchange == "NSE" and current.exchange != "NSE"):
            picked[r.name] = r

    result = sorted(picked.values(), key=lambda x: x.name)
    return result[:limit] if limit else result
