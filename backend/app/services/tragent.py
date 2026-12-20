"""Tragent sector overlay — consumed by Algotra, OFF by default.

Tragent is a separate research project that scores macro drivers (crude, gold,
the dollar, rates, AI capex …) into a per-sector stance. This module pulls that
stance and can tilt Algotra's composite score toward sectors Tragent likes.

Four deliberate safety properties, because `scoring.compute_scores` feeds
`autopaper.py` and therefore paper-trading decisions:

1. **Pull, not push.** Algotra decides when its scoring inputs change. Tragent
   cannot reach in and alter anything. We poll its REST endpoint on our schedule.

2. **Shadow by default.** With `TRAGENT_MODE=shadow` the tilt is computed and
   recorded but *never applied*. That lets you compare "score with tilt" against
   "score without" on real data before it can affect anything.

3. **Fails open.** If Tragent is down, slow, or returns nonsense, scoring
   proceeds exactly as it did before. A research dependency must never be able
   to break the trading system. The last good payload is persisted to disk so a
   restart doesn't lose the view — but a *stale* view is decayed, not trusted.

4. **Stale macro never tilts live prices.** The overlay carries the price-data
   cutoff it was built from. Once that cutoff ages past `TRAGENT_MAX_STALE_DAYS`
   (or Tragent flags any series stale), the tilt decays toward zero and then
   drops entirely, rather than pushing today's prices with last week's macro.

Why the caution: Tragent's own walk-forward test found its sector ranking has
**no demonstrated predictive power** (information coefficient ≈ 0 to −0.20 over
5-30 days, none significant, hit rates below 50%). The individual driver→sector
mechanisms calibrate well (~91% sign agreement), but the assembled ranking is
unproven. Treat `active` mode as an experiment, not an upgrade — and every
recommendation carries Tragent's own `ranking_not_prediction` flag saying so.
"""

from __future__ import annotations

import json
import time
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from ..config import get_settings

_CACHE: dict[str, Any] = {"overlay": None, "at": 0.0, "error": ""}
_TTL_SECONDS = 900.0

#: Where the last-good payload survives a restart. Sits next to algotra.db in the
#: backend working dir. Losing it is harmless — we just re-pull.
_CACHE_FILE = Path(__file__).resolve().parents[2] / ".tragent_overlay.json"

_SCHEMA = "tragent.sector_overlay.v2"

#: Documented default ceiling on how far the tilt can move a score, in Algotra
#: score points (15 points = one standard deviation). Overridable via
#: `TRAGENT_MAX_TILT`. Even at full conviction the tilt can never dominate the
#: technical/fundamental factors it is decorating.
MAX_TILT_POINTS = 6.0


def _settings():
    return get_settings()


def enabled() -> bool:
    return bool(getattr(_settings(), "tragent_enabled", False))


def mode() -> str:
    """'shadow' (record only) or 'active' (actually tilt the score)."""
    value = str(getattr(_settings(), "tragent_mode", "shadow")).lower()
    return value if value in ("shadow", "active") else "shadow"


def _max_tilt() -> float:
    """Configurable weight: the tilt's hard cap in Algotra score points."""
    try:
        return float(getattr(_settings(), "tragent_max_tilt", MAX_TILT_POINTS))
    except (TypeError, ValueError):
        return MAX_TILT_POINTS


def _max_stale_days() -> int:
    try:
        return int(getattr(_settings(), "tragent_max_stale_days", 3) or 3)
    except (TypeError, ValueError):
        return 3


# ── Persistence ───────────────────────────────────────────────────────


def _load_disk() -> None:
    """Seed the in-memory cache from the last-good payload on disk, once."""
    if _CACHE["overlay"] is not None:
        return
    try:
        data = json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
        overlay = data.get("overlay")
        if isinstance(overlay, dict) and overlay.get("schema") == _SCHEMA:
            _CACHE["overlay"] = overlay
            _CACHE["at"] = float(data.get("at", 0.0))
    except Exception:  # noqa: BLE001 — a missing/corrupt cache is not an error
        pass


def _save_disk() -> None:
    try:
        _CACHE_FILE.write_text(
            json.dumps({"overlay": _CACHE["overlay"], "at": _CACHE["at"]},
                       default=str),
            encoding="utf-8",
        )
    except Exception:  # noqa: BLE001 — persistence is best-effort
        pass


# ── Fetch ─────────────────────────────────────────────────────────────


def fetch_overlay(force: bool = False) -> dict | None:
    """Pull the overlay from Tragent. Returns None on any failure — never raises.

    Serves the last good payload (memory, then disk) while the source is
    unreachable, so a sleeping laptop doesn't cause a sudden regime change.
    """
    if not enabled():
        return None

    _load_disk()

    fresh = (
        _CACHE["overlay"] is not None
        and time.time() - float(_CACHE["at"]) < _TTL_SECONDS
    )
    if fresh and not force:
        return _CACHE["overlay"]

    base = str(getattr(_settings(), "tragent_url", "http://localhost:8100"))
    url = f"{base.rstrip('/')}/api/analysis/overlay"
    try:
        with httpx.Client(timeout=8.0) as client:
            payload = client.get(url).raise_for_status().json()
        if payload.get("schema") != _SCHEMA:
            raise ValueError(f"unexpected schema {payload.get('schema')!r}")
        if not payload.get("sectors"):
            raise ValueError("overlay carried no sectors")
    except Exception as exc:  # noqa: BLE001 — research input must never break scoring
        _CACHE["error"] = f"{type(exc).__name__}: {exc}"[:200]
        return _CACHE["overlay"]

    _CACHE["overlay"], _CACHE["at"], _CACHE["error"] = payload, time.time(), ""
    _save_disk()
    return payload


def maybe_refresh() -> None:
    """Background-loop hook: warm and persist the overlay on our schedule.

    TTL-guarded and fail-open — safe to call from the score-refresher thread.
    """
    try:
        fetch_overlay()
    except Exception:  # noqa: BLE001
        pass


# ── Freshness ─────────────────────────────────────────────────────────


def _freshness_factor(overlay: dict | None) -> tuple[float, str]:
    """A [0,1] multiplier on the tilt, from the overlay's own data freshness.

    1.0 while the price-data cutoff is within `TRAGENT_MAX_STALE_DAYS`; then a
    linear decay to 0 over the following window; 0 once any series is flagged
    stale or the cutoff can't be verified. Stale macro must not move live prices.
    """
    if not overlay:
        return 0.0, "no overlay"
    fresh = overlay.get("data_freshness") or {}
    stale = fresh.get("stale_series")
    if stale:
        return 0.0, f"dropped — {len(stale)} stale series flagged by Tragent"
    # `data_as_of` = Tragent's newest bar. Older Tragent builds only sent
    # `cutoff_date`, which is its staleness *threshold* (today − 7d), not the
    # data date — reading it as the data date pinned the age at 7 days and
    # zeroed every tilt. Kept only as a fallback for those builds.
    cutoff = fresh.get("data_as_of") or fresh.get("cutoff_date")
    try:
        age = (date.today() - date.fromisoformat(str(cutoff)[:10])).days
    except (TypeError, ValueError):
        return 0.0, "dropped — no verifiable data date"
    n = _max_stale_days()
    if age <= n:
        return 1.0, f"fresh ({age}d ≤ {n}d cutoff)"
    if age >= 2 * n:
        return 0.0, f"dropped — cutoff {age}d old (≥ {2 * n}d)"
    factor = round(1.0 - (age - n) / n, 3)
    return factor, f"decayed to {factor} — cutoff {age}d old"


# ── Tilt ──────────────────────────────────────────────────────────────

#: NSE trading-symbol series suffixes. Algotra instruments carry them
#: ("RELIANCE-EQ"); Tragent's symbol_sectors map ships bare tickers
#: ("RELIANCE"), so strip the suffix before looking a symbol up.
_NSE_SERIES = ("-EQ", "-BE", "-BZ", "-SM", "-ST", "-GB", "-IV", "-BL")


def _sector_of(symbol: str, symbol_sectors: dict) -> str | None:
    """Tragent's sector for an Algotra symbol, tolerating the -EQ series suffix."""
    if not symbol:
        return None
    hit = symbol_sectors.get(symbol)
    if hit:
        return hit
    s = symbol.upper()
    for suf in _NSE_SERIES:
        if s.endswith(suf):
            return symbol_sectors.get(s[: -len(suf)])
    return symbol_sectors.get(s)


# ── Industry fallback ─────────────────────────────────────────────────
# Tragent's curated symbol_sectors covers ~57 large caps. For everything else
# (including new listings) we match the stock's Screener industry, then sector,
# against the keyword rules Tragent ships in the overlay. Tragent owns the rules;
# Algotra only supplies the industry text it scraped.

_INDUSTRY: dict = {"map": {}, "at": 0.0}


def _industry_map() -> dict:
    """symbol -> (industry, sector) from InstrumentMeta, cached 10 minutes."""
    if time.time() - _INDUSTRY["at"] < 600:
        return _INDUSTRY["map"]
    try:
        from sqlalchemy import select

        from ..database import SessionLocal
        from ..models import InstrumentMeta

        db = SessionLocal()
        try:
            rows = db.execute(select(InstrumentMeta.symbol, InstrumentMeta.industry,
                                     InstrumentMeta.sector)
                              .where(InstrumentMeta.industry.isnot(None)
                                     | InstrumentMeta.sector.isnot(None))).all()
        finally:
            db.close()
        _INDUSTRY["map"] = {sym: (ind or "", sec or "") for sym, ind, sec in rows}
    except Exception:  # noqa: BLE001
        pass
    _INDUSTRY["at"] = time.time()
    return _INDUSTRY["map"]


def _sector_from_industry(symbol: str, rules: list, sectors: dict) -> str | None:
    ind, sec = _industry_map().get(symbol, ("", ""))
    for text in (ind.lower(), sec.lower()):
        if not text:
            continue
        for kw, target in rules:
            if kw in text and target in sectors:
                return target
    return None


def resolve_sector(symbol: str, overlay: dict | None) -> tuple[str | None, str | None]:
    """(Tragent sector, source) — source is 'ticker' (Tragent's curated map) or
    'industry' (keyword rule on the scraped Screener industry)."""
    if not overlay:
        return None, None
    hit = _sector_of(symbol, overlay.get("symbol_sectors") or {})
    if hit:
        return hit, "ticker"
    rules = overlay.get("industry_rules") or []
    if rules:
        hit = _sector_from_industry(symbol, rules, overlay.get("sectors") or {})
        if hit:
            return hit, "industry"
    return None, None


def tilt_for(
    symbol: str, overlay: dict | None, freshness: float | None = None
) -> tuple[float, dict | None]:
    """(tilt in score points, the sector view behind it) for one symbol.

    Returns (0.0, None) whenever Tragent has no opinion — an unmapped symbol (its
    correct default: Tragent has no view, not "average"), a missing sector, or a
    stance Tragent itself flagged unreliable. The tilt is scaled by conviction,
    clamped to the configured weight, then decayed by data freshness.
    """
    if not overlay:
        return 0.0, None
    if freshness is None:
        freshness, _ = _freshness_factor(overlay)

    sector, source = resolve_sector(symbol, overlay)
    if not sector:
        return 0.0, None
    view = (overlay.get("sectors") or {}).get(sector)
    if not view:
        return 0.0, None

    # Tragent's own rule gates already downgraded thin, stale or single-driver
    # views. Honour that rather than second-guessing it here.
    if view.get("downgraded_by"):
        return 0.0, {**view, "sector": sector, "sector_source": source,
                     "suppressed": "flagged by Tragent"}

    # Tragent's algotra_score is 100-centred like ours; its distance from 100 is
    # the raw view, scaled by conviction, clamped to the weight, decayed by age.
    raw = float(view.get("algotra_score") or 100.0) - 100.0
    conviction = float(view.get("conviction") or 0.0)
    cap = _max_tilt()
    tilt = max(-cap, min(cap, raw * conviction)) * freshness
    return round(tilt, 2) or 0.0, {**view, "sector": sector, "sector_source": source}


def apply(
    rows: list[dict], score_mode: str = "momentum", force_apply: bool = False
) -> list[dict]:
    """Annotate scored rows with Tragent's view; tilt only in `active` mode.

    Mutates and returns `rows`. Every row gains `tragent_*` fields so the shadow
    comparison is always inspectable, whichever mode is set — and the technical
    composite is preserved untouched in `score_without_tragent`.

    `force_apply=True` applies the tilt and re-ranks regardless of mode. It is
    used only by the read-only Tragent dashboard, so you can see the agent's own
    ranking straight from shadow mode without ever flipping to `active` (which is
    the only path that can touch the paper-trading score). It still obeys the
    momentum-scale-only and freshness rules — a stale overlay tilts nothing.

    **Only the momentum scale is ever tilted.** `compute_scores` returns two
    different scales: the 100-centred momentum score (15 points = 1 sigma) and
    the 0-100 Final/hybrid score, where 50 is autopaper's hard exit threshold.
    A tilt sized for the first is disproportionate on the second and could push
    a held position across that exit line — so an unvalidated research signal is
    kept out of the paper-trading exit logic entirely.
    """
    if not enabled():
        return rows

    tiltable = score_mode == "momentum"

    overlay = fetch_overlay()
    if not overlay:
        for row in rows:
            row["tragent_status"] = f"unavailable ({_CACHE['error'] or 'no data'})"
        return rows

    freshness, fresh_reason = _freshness_factor(overlay)
    active = (mode() == "active" or force_apply) and tiltable
    for row in rows:
        tilt, view = tilt_for(row.get("symbol", ""), overlay, freshness)
        row["tragent_tilt"] = tilt
        row["tragent_sector"] = view.get("sector") if view else None
        row["tragent_sector_source"] = view.get("sector_source") if view else None
        row["tragent_stance"] = view.get("stance") if view else None
        row["tragent_mode"] = mode()
        row["tragent_scale"] = score_mode
        row["tragent_freshness"] = freshness
        if not tiltable:
            # Recorded for inspection, never applied on this scale.
            row["tragent_tilt_suppressed"] = "score_mode is not the momentum scale"
        elif freshness < 1.0 and view and not view.get("suppressed"):
            row["tragent_tilt_suppressed"] = fresh_reason
        row["score_without_tragent"] = row.get("score")
        # The shadow number is what the score *would* be — recorded in both
        # modes so you can grade the idea before trusting it.
        row["score_with_tragent"] = round(float(row.get("score", 100.0)) + tilt, 1)
        if active and tilt:
            row["score"] = row["score_with_tragent"]
    if active:
        rows.sort(key=lambda r: -r["score"])
        for rank, row in enumerate(rows, 1):
            row["rank"] = rank
    return rows


def status() -> dict:
    """Diagnostics for the UI and for deciding whether to go active."""
    _load_disk()
    overlay = _CACHE["overlay"]
    freshness, fresh_reason = _freshness_factor(overlay)
    fresh = (overlay.get("data_freshness") or {}) if overlay else {}
    return {
        "enabled": enabled(),
        "mode": mode(),
        "url": str(getattr(_settings(), "tragent_url", "")),
        "max_tilt_points": _max_tilt(),
        "max_stale_days": _max_stale_days(),
        "overlay_age_seconds": round(time.time() - float(_CACHE["at"]), 1)
        if _CACHE["at"] else None,
        "last_error": _CACHE["error"] or None,
        "sectors_available": len(overlay.get("sectors", {})) if overlay else 0,
        "symbols_mapped": len(overlay.get("symbol_sectors", {})) if overlay else 0,
        "industry_rules": len(overlay.get("industry_rules") or []) if overlay else 0,
        "symbols_with_industry": len(_industry_map()),
        "generated_at": overlay.get("generated_at") if overlay else None,
        "cutoff_date": fresh.get("cutoff_date"),
        "data_as_of": fresh.get("data_as_of"),
        "stale_series": fresh.get("stale_series") or [],
        "freshness_factor": freshness,
        "freshness": fresh_reason,
        "caveat": (
            "Tragent's sector ranking is NOT validated — its own walk-forward "
            "test found no predictive power (IC ~0). Shadow mode records what it "
            "would do; active mode lets it tilt scores by at most "
            f"{_max_tilt()} points, decayed once its data cutoff ages past "
            f"{_max_stale_days()} days."
        ),
    }
