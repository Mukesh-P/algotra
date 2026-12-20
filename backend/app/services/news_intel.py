"""News Intelligence (NIS) — a LIVE, never-stale headline-materiality signal.

Answers edits.txt §14-17 with data that is actually free and reachable:

  • Google News RSS (per stock, `when:7d`)  — works everywhere, no key. Primary.
  • BSE official announcements API           — official filings (materiality +
    earliness). Best-effort: BSE serves data only to India-resident/browser
    sessions, so from a foreign/datacenter IP it returns empty — this fails open
    and lights up in an India deployment.

NIS scores the *freshest* material headline, decayed by age so old news scores ~0
(that is the "never outdated" property: only live, recent material moves the
score). It is a headline-materiality heuristic, NOT a validated predictor — same
honesty caveat as the rest of the project.

Two surfaces:
  • `for_symbol(symbol, name)` — on-demand per-stock NIS from Google News, cached
    ~10 min so a repeat view is instant but re-fetched when stale. This is the
    live piece and is verifiable anywhere.
  • `nis_for(symbol)` + `maybe_refresh()` — a universe-wide badge fed by the BSE
    all-market stream, background-warmed (empty off-India; live in deployment).
"""

from __future__ import annotations

import math
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote_plus

import httpx

_UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
       "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}

_NSE_SERIES = ("-EQ", "-BE", "-BZ", "-SM", "-ST", "-GB", "-IV", "-BL")


def _bare(symbol: str) -> str:
    s = (symbol or "").upper()
    for suf in _NSE_SERIES:
        if s.endswith(suf):
            return s[: -len(suf)]
    return s


# ── Materiality (edits.txt §15) — regex patterns, word-boundary safe ──────
# (pattern, weight). Positive = bullish, negative = bearish. Matched
# case-insensitively against the headline; the strongest |weight| wins per item.
_MATERIALITY: list[tuple[re.Pattern, int]] = [
    (re.compile(r"\b(takeover|acquisition|acquires?|to acquire|merger|open offer)\b", re.I), 95),
    (re.compile(r"\b(bags?|wins?|receives?|awarded|secures?)\b.{0,25}\border\b", re.I), 88),
    (re.compile(r"\border\b.{0,20}\bworth\b", re.I), 85),
    (re.compile(r"\b(fda|usfda|cdsco|regulatory)\b.{0,20}\bapprov", re.I), 90),
    (re.compile(r"\bapprov(al|ed|es)\b", re.I), 60),
    (re.compile(r"\bbuyback\b", re.I), 75),
    (re.compile(r"\b(qip|fund ?rais(e|es|ing)|rights issue|preferential (issue|allotment))\b", re.I), 78),
    (re.compile(r"\b(stake|investment|invests?)\b", re.I), 60),
    (re.compile(r"\bpartnership|joint venture|\bjv\b|collaborat", re.I), 68),
    (re.compile(r"\b(bonus issue|stock split|record date)\b", re.I), 45),
    (re.compile(r"\bprofit\b.{0,15}(jump|surg|soar|rise|ris|doubl|up\b)", re.I), 78),
    (re.compile(r"\b(record high|all-time high|52-?week high|hits? upper circuit)\b", re.I), 60),
    (re.compile(r"\b(upgrade[sd]?|raises? target|target price hik)", re.I), 65),
    (re.compile(r"\b(expansion|new (plant|facility|capacity)|capex)\b", re.I), 55),
    # bearish
    (re.compile(r"\b(fraud|scam|siphon)", re.I), -100),
    (re.compile(r"\b(default|insolvency|nclt|bankrupt|liquidation)\b", re.I), -100),
    (re.compile(r"\b(debar(red|ment)?|blacklist)", re.I), -92),
    (re.compile(r"\b(resign(s|ed|ation)?|steps? down|quits?)\b", re.I), -60),
    (re.compile(r"\b(profit|net)\b.{0,12}(fall|fell|drop|declin|plunge|slump|down\b)", re.I), -75),
    (re.compile(r"\b(net loss|posts? (a )?loss|slips? into (the )?red)\b", re.I), -80),
    (re.compile(r"\b(penalt(y|ies)|fined|show[- ]cause|probe|raid|searches?)\b", re.I), -68),
    (re.compile(r"\bpledge[ds]?\b", re.I), -65),
    (re.compile(r"\b(downgrade[sd]?|rating cut|guidance cut|cuts? (target|estimate|rating))\b", re.I), -78),
    (re.compile(r"\b(52-?week low|all-time low|hits? lower circuit|crash|tank[s]?)\b", re.I), -60),
]


def _materiality(title: str) -> int:
    best = 0
    for pat, w in _MATERIALITY:
        if pat.search(title) and abs(w) > abs(best):
            best = w
    return best


def _score(items: list[tuple[str, str]], terms: list[str] | None = None) -> dict:
    """items = [(title, pubDate)] → NIS with direction, recency-decayed so stale
    news scores ~0 (the 'never outdated' property).

    `terms` is a relevance gate: an item counts only if its title actually names
    the company (kills generic 'stocks to watch' roundups and loosely-matched
    Google-News results that merely share a keyword)."""
    now = datetime.now(timezone.utc)
    terms = [t for t in (terms or []) if t]
    mats = []
    for title, pubdate in items:
        if terms and not any(t in title.lower() for t in terms):
            continue                      # not actually about this company
        m = _materiality(title)
        if not m:
            continue
        try:
            age = max(0.0, (now - parsedate_to_datetime(pubdate)).total_seconds() / 86400.0)
        except Exception:  # noqa: BLE001
            age = 999.0
        recency = math.exp(-age / 7.0)          # 7-day half-life-ish decay
        mats.append({"m": m, "recency": recency, "age_days": round(age, 1), "title": title})
    if not mats:
        return {"nis": 0, "direction": "NEUTRAL", "material_count": 0,
                "top_headline": None, "top_age_days": None, "headlines": []}
    strongest = max(abs(x["m"]) * x["recency"] for x in mats)
    confirm = min(1.0, len(mats) / 3.0)         # more independent material items = more confidence
    nis = int(round(min(100.0, strongest * (0.6 + 0.4 * confirm))))
    net = sum(x["m"] * x["recency"] for x in mats)
    top = max(mats, key=lambda x: abs(x["m"]) * x["recency"])
    mats.sort(key=lambda x: x["age_days"])
    return {
        "nis": nis,
        "direction": "BULLISH" if net > 0 else ("BEARISH" if net < 0 else "NEUTRAL"),
        "material_count": len(mats),
        "top_headline": top["title"][:160],
        "top_age_days": top["age_days"],
        "headlines": [{"title": x["title"][:160], "age_days": x["age_days"],
                       "impact": x["m"]} for x in mats[:8]],
    }


# ── Google News RSS (per-stock, live) ─────────────────────────────────────
_ITEM = re.compile(r"<item>(.*?)</item>", re.S)
_TITLE = re.compile(r"<title>(.*?)</title>", re.S)
_PUB = re.compile(r"<pubDate>(.*?)</pubDate>", re.S)
_PER_TTL = 600.0   # per-stock cache: live but not hammering (re-fetch after 10 min)
_per_cache: dict[str, tuple[float, dict]] = {}


def _google_news(query: str) -> list[tuple[str, str]]:
    url = ("https://news.google.com/rss/search?q="
           + quote_plus(f"{query} when:7d")
           + "&hl=en-IN&gl=IN&ceid=IN:en")
    try:
        r = httpx.get(url, headers=_UA, timeout=15, follow_redirects=True)
        out = []
        for block in _ITEM.findall(r.text):
            t = _TITLE.search(block)
            p = _PUB.search(block)
            if t:
                out.append((re.sub(r"&amp;", "&", t.group(1)).strip(),
                            p.group(1).strip() if p else ""))
        return out
    except Exception:  # noqa: BLE001 — news must never break scoring
        return []


def for_symbol(symbol: str, name: str | None = None) -> dict:
    """Live per-stock NIS from Google News (last 7 days), cached ~10 min."""
    base = _bare(symbol)
    key = base
    hit = _per_cache.get(key)
    if hit and time.time() - hit[0] < _PER_TTL:
        return hit[1]
    q = f'"{name or base}" share NSE'
    # Relevance terms: the full name, the ticker, and the name's first word (≥4 chars).
    terms = {base.lower(), (name or base).lower()}
    first = (name or "").split()[0].lower() if name else ""
    if len(first) >= 4:
        terms.add(first)
    res = _score(_google_news(q), terms=list(terms))
    res["symbol"] = base
    res["source"] = "google_news"
    res["as_of"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    _per_cache[key] = (time.time(), res)
    return res


# ── BSE official announcements (universe badge; best-effort) ───────────────
_BSE_URL = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
_BSE_HDR = {**_UA, "Origin": "https://www.bseindia.com",
            "Referer": "https://www.bseindia.com/",
            "Accept": "application/json, text/plain, */*"}
_UNIV_TTL = 300.0   # keep the universe feed live: refresh every ~5 min
_univ: dict[str, Any] = {"nis": {}, "at": 0.0, "reachable": False, "error": ""}


def _bse_recent(days: int = 3) -> list[dict]:
    """All-market BSE announcements for the last `days`. Empty (not an error) when
    BSE geo/IP-filters the caller — the feed simply stays unpopulated off-India."""
    end = datetime.now()
    start = end - timedelta(days=days)
    params = {"pageno": 1, "strCat": "-1", "subcategory": "-1",
              "strPrevDate": start.strftime("%Y%m%d"), "strToDate": end.strftime("%Y%m%d"),
              "strSearch": "P", "strscrip": "", "strType": "C"}
    rows: list[dict] = []
    try:
        with httpx.Client(headers=_BSE_HDR, timeout=20, follow_redirects=True) as c:
            c.get("https://www.bseindia.com/")   # prime session
            for page in range(1, 6):             # cap at 5 pages
                params["pageno"] = page
                data = c.get(_BSE_URL, params=params).json()
                table = data.get("Table") if isinstance(data, dict) else None
                if not table:
                    break
                rows.extend(table)
        _univ["reachable"] = bool(rows)
        _univ["error"] = "" if rows else "reachable but empty (BSE geo/IP-filters this host)"
    except Exception as exc:  # noqa: BLE001
        _univ["error"] = f"{type(exc).__name__}"
    return rows


def refresh_universe() -> dict:
    """Rebuild the universe NIS map from the BSE stream. Never raises. Keyed by
    bare NSE symbol (via each announcement's scrip name)."""
    rows = _bse_recent(days=3)
    by_scrip: dict[str, list[tuple[str, str]]] = {}
    for a in rows:
        sym = _bare(str(a.get("NSURL") or a.get("SCRIP_CD") or a.get("SLONGNAME") or ""))
        head = str(a.get("NEWSSUB") or a.get("HEADLINE") or "")
        when = str(a.get("NEWS_DT") or a.get("DT_TM") or "")
        if head:
            by_scrip.setdefault(sym, []).append((head, when))
    _univ["nis"] = {sym: _score(items) for sym, items in by_scrip.items()}
    _univ["at"] = time.time()
    return {"reachable": _univ["reachable"], "symbols": len(_univ["nis"]),
            "error": _univ["error"] or None}


def maybe_refresh() -> None:
    """Background-loop hook: keep the universe feed live (TTL-guarded, fail-open)."""
    try:
        if time.time() - float(_univ["at"]) >= _UNIV_TTL:
            refresh_universe()
    except Exception:  # noqa: BLE001
        pass


def nis_for(symbol: str) -> dict | None:
    """Universe-badge NIS for a symbol (from the BSE stream), or None."""
    return _univ["nis"].get(_bare(symbol))


def status() -> dict:
    return {
        "primary_source": "google_news (per-stock, live, when:7d)",
        "universe_source": "bse_announcements (best-effort)",
        "universe_reachable": _univ["reachable"],
        "universe_symbols": len(_univ["nis"]),
        "universe_age_seconds": round(time.time() - float(_univ["at"]), 1) if _univ["at"] else None,
        "universe_note": _univ["error"] or "ok",
        "caveat": ("NIS is a live headline-materiality heuristic (fresh news only — "
                   "stale items decay to ~0), not a validated predictor. BSE feed is "
                   "empty off-India (geo/IP-filtered); Google-News per-stock works anywhere."),
    }
