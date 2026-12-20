"""Curated GLOBAL (US) universe for the Global dashboard: US oil & energy, broad
large-caps, and index/sector ETFs. Cached via yfinance under exchange='US'.

No fundamentals (ROE/promoter/FII·DII) — those are India-only from Screener — so
the Global dashboard scores on the TECHNICAL model (trend/momentum/RS/risk) only.
"""

from __future__ import annotations

# group -> tickers (Yahoo symbols; US tickers need no suffix)
GLOBAL_GROUPS: dict[str, list[str]] = {
    "Energy": [
        "XOM", "CVX", "COP", "OXY", "SLB", "MPC", "VLO", "EOG", "PSX", "HAL",
        "DVN", "HES", "WMB", "KMI", "BKR", "FANG", "MRO", "APA", "CTRA", "XLE",
    ],
    "Large-cap": [
        "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "TSLA", "BRK-B", "JPM",
        "V", "MA", "UNH", "JNJ", "WMT", "PG", "HD", "AVGO", "COST", "LLY", "ABBV",
        "KO", "PEP", "MRK", "BAC", "NFLX", "AMD", "INTC", "CRM", "DIS", "ORCL",
        "MCD", "NKE", "CAT", "BA", "GE",
    ],
    "Index/ETF": [
        "SPY", "QQQ", "DIA", "IWM", "VTI", "EFA", "EEM", "XLF", "XLK", "XLV",
        "XLY", "XLI", "GLD", "TLT",
    ],
    "Commodities": [
        # Futures (Yahoo '=F') + liquid ETF trackers as fallback/companions.
        "CL=F", "BZ=F", "NG=F", "GC=F", "SI=F", "HG=F",      # WTI, Brent, NatGas, Gold, Silver, Copper
        "USO", "BNO", "UNG", "SLV", "CPER",                  # ETF equivalents
    ],
}

# Pretty labels for tickers that aren't self-explanatory (used by the UI/describe).
TICKER_LABEL: dict[str, str] = {
    "CL=F": "WTI Crude", "BZ=F": "Brent Crude", "NG=F": "Natural Gas",
    "GC=F": "Gold", "SI=F": "Silver", "HG=F": "Copper",
    "USO": "WTI Crude ETF", "BNO": "Brent Crude ETF", "UNG": "Nat Gas ETF",
    "SLV": "Silver ETF", "CPER": "Copper ETF",
}

# S&P 500 index — the Global market-regime benchmark (like NIFTY for India).
GLOBAL_BENCHMARK = "^GSPC"


def ticker_group() -> dict[str, str]:
    """symbol -> group label."""
    return {t: g for g, ts in GLOBAL_GROUPS.items() for t in ts}


def all_tickers() -> list[str]:
    seen: dict[str, None] = {}
    for ts in GLOBAL_GROUPS.values():
        for t in ts:
            seen.setdefault(t, None)
    return list(seen.keys())
