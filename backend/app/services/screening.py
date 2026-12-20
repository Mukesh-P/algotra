"""The screened universe (from a Screener.in export).

Screener.in has no public API and its terms prohibit scraping, so the workflow
is: build the screen on screener.in, export the matching stocks, and import that
CSV here. Screener does the fundamental filtering (promoter / FII / DII); this
module stores the resulting list (with holdings when present) and, optionally,
re-applies thresholds. The backtest/paper universe can then be restricted to it.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Fundamentals, Instrument


def count(db: Session) -> int:
    return int(db.scalar(select(func.count()).select_from(Fundamentals)) or 0)


def pe_map(db: Session) -> dict[str, float]:
    return {r.symbol: r.pe for r in db.scalars(select(Fundamentals)).all() if r.pe is not None}


def fii_dii_map(db: Session) -> dict[str, tuple]:
    """symbol -> (fii_pct, dii_pct), either may be None."""
    return {r.symbol: (r.fii_pct, r.dii_pct) for r in db.scalars(select(Fundamentals)).all()}


def shareholding_map(db: Session) -> dict[str, tuple]:
    """symbol -> (promoter_pct, fii_pct, dii_pct), any may be None."""
    return {r.symbol: (r.promoter_pct, r.fii_pct, r.dii_pct)
            for r in db.scalars(select(Fundamentals)).all()}


def fundamentals_map(db: Session) -> dict[str, dict]:
    """All fundamentals per symbol (for the hybrid score)."""
    return {r.symbol: {"pe": r.pe, "sales_growth": r.sales_growth,
                       "profit_growth": r.profit_growth, "roe": r.roe, "roce": r.roce,
                       "promoter": r.promoter_pct, "fii": r.fii_pct, "dii": r.dii_pct,
                       "public": r.public_pct, "others": r.others_pct,
                       "pledge": r.pledge}
            for r in db.scalars(select(Fundamentals)).all()}


def pledge_map(db: Session) -> dict[str, float]:
    """symbol -> promoter pledge % (0 = no meaningful pledge)."""
    return {r.symbol: r.pledge for r in db.scalars(select(Fundamentals)).all()
            if r.pledge is not None}


def growth_map(db: Session) -> dict[str, float]:
    """symbol -> average of available 3yr sales & profit growth."""
    out: dict[str, float] = {}
    for r in db.scalars(select(Fundamentals)).all():
        vals = [v for v in (r.sales_growth, r.profit_growth) if v is not None]
        if vals:
            out[r.symbol] = sum(vals) / len(vals)
    return out


def status(db: Session) -> dict:
    n = count(db)
    sample = db.scalars(select(Fundamentals.symbol).limit(8)).all()
    return {"loaded": n, "sample": list(sample)}


def screened_symbols(
    db: Session,
    min_promoter: float | None = None,
    min_fii: float | None = None,
    min_dii: float | None = None,
) -> set[str] | None:
    """Angel trading symbols in the screened set that pass the given thresholds.
    Returns None when no screen has been imported (caller should not restrict).
    STRICT: a threshold requires actual data at or above it — missing data fails,
    so partial scrapes can't sneak stocks through the institutional filter."""
    rows = db.scalars(select(Fundamentals)).all()
    if not rows:
        return None

    out: set[str] = set()
    for r in rows:
        if min_promoter is not None:
            if r.promoter_pct is None or r.promoter_pct < min_promoter:
                continue
        if min_fii is not None or min_dii is not None:
            fii_ok = min_fii is not None and r.fii_pct is not None and r.fii_pct >= min_fii
            dii_ok = min_dii is not None and r.dii_pct is not None and r.dii_pct >= min_dii
            if not (fii_ok or dii_ok):
                continue
        out.add(r.symbol)
    return out


def _match_instrument(db: Session, *, nse_code: str | None, bse_code: str | None,
                      name: str | None) -> Instrument | None:
    """Map a Screener row to an Angel instrument. NSE code → '<CODE>-EQ' on NSE;
    BSE code → Angel BSE token; else best-effort name match."""
    if nse_code:
        code = nse_code.strip().upper()
        inst = db.scalars(
            select(Instrument).where(Instrument.exchange == "NSE", Instrument.symbol == f"{code}-EQ")
        ).first()
        if inst:
            return inst
    if bse_code:
        code = bse_code.strip()
        inst = db.scalars(
            select(Instrument).where(Instrument.exchange == "BSE", Instrument.token == code)
        ).first()
        if inst:
            return inst
    if name:
        key = name.strip().upper()
        inst = db.scalars(
            select(Instrument).where(Instrument.exchange == "NSE", Instrument.name == key)
        ).first()
        if inst:
            return inst
    return None


def upsert(db: Session, rows: list[dict]) -> dict:
    """rows: parsed CSV dicts with any of nse_code/bse_code/name + promoter/fii/dii.
    Returns match stats."""
    matched = 0
    unmatched: list[str] = []
    for row in rows:
        inst = _match_instrument(
            db, nse_code=row.get("nse_code"), bse_code=row.get("bse_code"), name=row.get("name")
        )
        if inst is None:
            unmatched.append(row.get("nse_code") or row.get("name") or row.get("bse_code") or "?")
            continue
        existing = db.scalars(
            select(Fundamentals).where(
                Fundamentals.symbol == inst.symbol, Fundamentals.exchange == inst.exchange
            )
        ).first()
        if existing is None:
            existing = Fundamentals(symbol=inst.symbol, exchange=inst.exchange)
            db.add(existing)
        existing.name = row.get("name") or inst.name
        existing.promoter_pct = row.get("promoter_pct")
        existing.fii_pct = row.get("fii_pct")
        existing.dii_pct = row.get("dii_pct")
        existing.public_pct = row.get("public_pct")
        existing.others_pct = row.get("others_pct")
        existing.pe = row.get("pe")
        existing.sales_growth = row.get("sales_growth")
        existing.profit_growth = row.get("profit_growth")
        existing.pledge = row.get("pledge")
        existing.roe = row.get("roe")
        existing.roce = row.get("roce")
        existing.updated_at = datetime.utcnow()
        _save_identity(db, inst, row)
        matched += 1
    db.commit()
    return {"matched": matched, "unmatched": len(unmatched), "unmatched_sample": unmatched[:15]}


def _save_identity(db: Session, inst, row: dict) -> None:
    """Company name + sector/industry (from the Screener page) onto the listing's
    InstrumentMeta — what search-by-name and the Tragent sector map read."""
    from ..models import InstrumentMeta

    meta = db.scalars(select(InstrumentMeta).where(
        InstrumentMeta.token == inst.token, InstrumentMeta.exchange == inst.exchange)).first()
    if meta is None:
        meta = InstrumentMeta(token=inst.token, exchange=inst.exchange, symbol=inst.symbol)
        db.add(meta)
    for key in ("company_name", "sector", "industry"):
        if row.get(key):
            setattr(meta, key, row[key])
    meta.fund_checked_at = datetime.utcnow()
    meta.fund_status = "ok"


def clear(db: Session) -> None:
    from sqlalchemy import delete

    db.execute(delete(Fundamentals))
    db.commit()
