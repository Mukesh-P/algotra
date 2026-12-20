"""Ace / superstar investor holdings — an optional badge layer for Tragent.

The Tragent dashboard can mark stocks that well-known Indian investors hold. That
mapping (investor → stocks) is NOT in any exchange feed and changes every quarter
with a disclosure lag, so it lives in its own `ace_holdings` table, populated one
of two ways:

  • `import_mapping(db, {...})` — a manual/CSV drop of {investor: [symbols]}.
  • `refresh_from_source()`      — a best-effort scrape of a public source.

Both fail open: if nothing is populated, the badge simply never shows and the
rest of the dashboard is unaffected. We deliberately never hardcode guessed
holdings — showing "investor X holds Y" when it's wrong would be worse than
showing nothing.
"""

from __future__ import annotations

import re
import time

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import AceHolding

#: The tracked investors (deduped, order preserved). Names only — holdings come
#: from the table above, not from this list.
ACE_INVESTORS: list[str] = [
    "Radhakishan Damani", "Ashish Kacholia", "Mukul Agrawal", "Vijay Kedia",
    "Porinju Veliyath", "Dolly Khanna", "Rekha Jhunjhunwala", "Ashish Dhawan",
    "Sunil Singhania", "Nemish Shah", "Ramesh Damani", "Raamdeo Agrawal",
    "Anil Kumar Goel", "Madhusudan Kela", "Akash Bhansali", "Mohnish Pabrai",
    "Saurabh Mukherjea", "Sanjay Bakshi", "Basant Maheshwari", "Vijay Chopra",
    "Radhika Gupta", "Alok Jain", "Ashish Chugh", "Sunil Subramaniam",
    "Nilesh Shah", "Bharat Shah", "Prashant Jain", "Kenneth Andrade",
]

#: NSE series suffixes — the ace table stores bare tickers ("RELIANCE"); Algotra
#: symbols carry the series ("RELIANCE-EQ"). Strip before matching.
_NSE_SERIES = ("-EQ", "-BE", "-BZ", "-SM", "-ST", "-GB", "-IV", "-BL")


def _bare(symbol: str) -> str:
    s = (symbol or "").upper()
    for suf in _NSE_SERIES:
        if s.endswith(suf):
            return s[: -len(suf)]
    return s


# ── Finology Ticker scrape ─────────────────────────────────────────────
# Public, no-login, server-rendered holdings sourced from the mandatory
# quarterly ≥1% shareholding disclosures. URL: ticker.finology.in/investor/<slug>.
_FINOLOGY = "https://ticker.finology.in/investor/{slug}"
_UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
       "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
# Names whose Finology slug isn't just kebab-case of the name.
_SLUG_OVERRIDE = {
    "Rekha Jhunjhunwala": "rakesh-jhunjhunwala",   # book filed under the Jhunjhunwala name
    "Porinju Veliyath": "porinju-v-veliyath",
    "Nemish Shah": "nemish-s-shah",
    "Akash Bhansali": "akash-bhanshali",           # Finology's spelling
}
# Holdings-table row: <td class="left"><a href='/company/TICKER'>Name</a></td> … <td id="td0">stake</td>
_ROW = re.compile(r"<td class=\"left\"><a href='/company/([A-Z0-9&.\-]+)'>([^<]+)</a></td>")


def _slug(name: str) -> str:
    return _SLUG_OVERRIDE.get(name, name.lower().replace(" ", "-"))


def _parse_finology(html: str) -> list[tuple[str, str, float | None]]:
    """(ticker, company name, stake %) rows from a Finology investor page.
    Skips unlisted 'SCRIP-nnnnn' placeholders — they're not tradeable tickers."""
    out: list[tuple[str, str, float | None]] = []
    for m in _ROW.finditer(html):
        tkr, cname = m.group(1), m.group(2).strip()
        if tkr.startswith("SCRIP-"):
            continue
        pm = re.search(r'id="td0"[^>]*>\s*([\d.]+)', html[m.end():m.end() + 300])
        out.append((tkr, cname, float(pm.group(1)) if pm else None))
    return out


def holders_map(db: Session) -> dict[str, list[str]]:
    """{bare NSE symbol -> [investor names]} for every populated holding."""
    out: dict[str, list[str]] = {}
    for h in db.scalars(select(AceHolding)).all():
        out.setdefault(_bare(h.symbol), []).append(h.investor)
    for sym in out:
        out[sym].sort()
    return out


def holders_for(symbol: str, hmap: dict[str, list[str]]) -> list[str]:
    """Investors holding an Algotra symbol (tolerating the -EQ suffix)."""
    return hmap.get(_bare(symbol), [])


def import_mapping(db: Session, mapping: dict[str, list[str]],
                   source: str = "manual") -> int:
    """Upsert {investor: [symbols]} (or {symbol: [investors]} — auto-detected).
    Returns the number of (investor, symbol) rows written."""
    # Auto-detect orientation: if the keys look like our investor names, it's
    # investor->symbols; otherwise treat keys as symbols->investors.
    known = {n.lower() for n in ACE_INVESTORS}
    pairs: list[tuple[str, str]] = []
    for k, vals in (mapping or {}).items():
        if k.lower() in known:
            pairs += [(k, v) for v in vals]
        else:
            pairs += [(v, k) for v in vals]

    written = 0
    for investor, symbol in pairs:
        sym = _bare(symbol)
        if not investor or not sym:
            continue
        existing = db.scalar(
            select(AceHolding).where(AceHolding.investor == investor,
                                     AceHolding.symbol == sym))
        if existing:
            existing.source = source
        else:
            db.add(AceHolding(investor=investor, symbol=sym, source=source))
        written += 1
    db.commit()
    return written


def refresh_from_source(db: Session) -> dict:
    """Scrape Finology Ticker for each tracked investor and (re)populate the
    holdings table. Public / no-login; sourced from the mandatory quarterly ≥1%
    shareholding disclosures.

    Per-investor replace: an investor's rows are cleared and rewritten so the
    table always reflects the latest disclosed holdings. Fail-open per investor —
    one bad fetch never aborts the rest, and nothing is guessed. Slow (~28
    sequential fetches); run it off the request path (background thread / script).
    """
    written = 0
    per: dict[str, object] = {}
    for investor in ACE_INVESTORS:
        try:
            r = httpx.get(_FINOLOGY.format(slug=_slug(investor)), headers=_UA,
                          timeout=15, follow_redirects=True)
        except Exception:  # noqa: BLE001 — one investor failing must not abort the run
            per[investor] = "unreachable"
            continue
        holds = _parse_finology(r.text) if r.status_code == 200 else []
        if not holds:
            per[investor] = 0   # fund managers / no personal ≥1% filings, or a slug miss
            continue
        # Replace this investor's rows so stale holdings drop out.
        db.execute(delete(AceHolding).where(AceHolding.investor == investor,
                                            AceHolding.source == "finology"))
        for tkr, _cname, stake in holds:
            db.add(AceHolding(investor=investor, symbol=_bare(tkr),
                              exchange="NSE", stake_pct=stake, source="finology"))
            written += 1
        per[investor] = len(holds)
        time.sleep(0.4)   # be polite to the source
    db.commit()
    populated = sum(1 for v in per.values() if isinstance(v, int) and v > 0)
    return {"available": True, "source": "ticker.finology.in",
            "written": written, "investors_populated": populated,
            "per_investor": per}


def status(db: Session) -> dict:
    rows = db.scalars(select(AceHolding)).all()
    by_investor: dict[str, int] = {}
    for h in rows:
        by_investor[h.investor] = by_investor.get(h.investor, 0) + 1
    src = ", ".join(sorted({h.source for h in rows if h.source})) or None
    return {
        "investors_tracked": len(ACE_INVESTORS),
        "holdings_rows": len(rows),
        "symbols_covered": len({_bare(h.symbol) for h in rows}),
        "investors_with_holdings": len(by_investor),
        "source": src,
        "note": (f"Holdings from {src} — mandatory quarterly ≥1% shareholding "
                 "disclosures. Ace investors mostly hold small/mid-caps, so few "
                 "overlap Tragent's large-cap set. Nothing is guessed." if rows
                 else "Holdings empty until scraped or imported — nothing is guessed."),
    }
