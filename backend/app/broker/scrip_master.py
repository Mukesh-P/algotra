"""Download Angel One's public scrip master and filter it to the tradable
universe for this platform: **NSE + BSE cash equity only**.

Everything else is excluded at the data layer:
  - F&O (futures/options on stocks and indices)
  - currency derivatives
  - commodities (MCX)
  - indices themselves

The scrip master is a single public JSON file, so this works without any
broker login. Each row looks like:

    {"token": "3045", "symbol": "SBIN-EQ", "name": "SBIN", "expiry": "",
     "strike": "-1.000000", "lotsize": "1", "instrumenttype": "",
     "exch_seg": "NSE", "tick_size": "5.000000"}
"""

from __future__ import annotations

import httpx

from ..config import get_settings

# instrumenttype values that mark a derivative / non-cash instrument.
DERIVATIVE_TYPES = {
    "FUTSTK", "OPTSTK", "FUTIDX", "OPTIDX", "FUTCUR", "OPTCUR",
    "FUTCOM", "OPTFUT", "OPTCOM", "FUTBAS", "FUTIRC", "FUTIRT",
    "UNDCUR", "UNDIRC", "UNDIRD", "UNDIRT", "INDEX", "AMXIDX", "COMDTY",
}

# NSE cash-equity trading symbols carry these series suffixes. -EQ is the
# normal rolling-settlement series; -BE is trade-to-trade (kept, but flagged
# as less liquid). Everything else on NSE (indices, ETFs w/ other suffixes)
# is dropped for Phase 1.
NSE_EQUITY_SUFFIXES = ("-EQ",)


def _to_int(value, default: int = 1) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _to_float(value, default: float = 0.05) -> float:
    try:
        # Angel reports tick_size in paise * 100 style floats, e.g. "5.000000"
        # meaning 0.05. Divide by 100 to get rupees.
        return round(float(value) / 100.0, 4)
    except (TypeError, ValueError):
        return default


def _is_cash_equity(row: dict) -> bool:
    seg = (row.get("exch_seg") or "").strip().upper()
    if seg not in ("NSE", "BSE"):
        return False

    # Any expiry => derivative.
    if str(row.get("expiry") or "").strip():
        return False

    itype = (row.get("instrumenttype") or "").strip().upper()
    if itype in DERIVATIVE_TYPES:
        return False

    symbol = (row.get("symbol") or "").strip().upper()
    if seg == "NSE":
        return symbol.endswith(NSE_EQUITY_SUFFIXES)
    # BSE cash equities have an empty instrumenttype in the master.
    return itype == ""


def fetch_equity_instruments(url: str | None = None, timeout: float = 60.0) -> list[dict]:
    """Download + filter the scrip master. Returns a list of normalized dicts."""
    url = url or get_settings().scrip_master_url
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get(url)
        resp.raise_for_status()
        raw = resp.json()

    out: list[dict] = []
    for row in raw:
        if not _is_cash_equity(row):
            continue
        seg = (row.get("exch_seg") or "").strip().upper()
        symbol = (row.get("symbol") or "").strip().upper()
        name = (row.get("name") or "").strip().upper() or symbol
        out.append(
            {
                "token": str(row.get("token") or "").strip(),
                "symbol": symbol,
                "name": name,
                "exchange": seg,
                "lot_size": _to_int(row.get("lotsize"), 1),
                "tick_size": _to_float(row.get("tick_size"), 0.05),
            }
        )
    return out
