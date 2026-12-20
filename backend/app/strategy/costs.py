"""Realistic Indian equity **delivery** transaction costs.

This is the crux of Phase 2: a screen can look great gross and die net. Every
number here is configurable so you can stress-test assumptions. Defaults reflect
NSE cash-delivery charges as of 2024-25 (Angel One brokerage schedule).

Slippage is handled at the *price* level in the backtest (entry filled worse,
exit filled worse), so it is intentionally NOT part of this fee model to avoid
double counting.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass
class CostModel:
    # Brokerage per order: min(cap, pct * order_value). Angel delivery = lower
    # of ₹20 or 0.1%.
    brokerage_pct: float = 0.001
    brokerage_cap: float = 20.0

    # Securities Transaction Tax — 0.1% on BOTH buy and sell for delivery.
    stt_pct: float = 0.001
    # Exchange transaction charge (NSE cash ~0.00297%).
    exch_txn_pct: float = 0.0000297
    # SEBI turnover fee (₹10 per crore).
    sebi_pct: float = 0.0000010
    # Stamp duty — 0.015% on BUY side only (delivery).
    stamp_pct: float = 0.00015
    # GST — 18% on (brokerage + exchange txn + SEBI fee).
    gst_pct: float = 0.18
    # Depository (DP) charge per sell transaction, per scrip.
    dp_per_sell: float = 15.0

    def brokerage(self, order_value: float) -> float:
        return min(self.brokerage_cap, self.brokerage_pct * order_value)

    def round_trip(self, buy_value: float, sell_value: float) -> dict:
        """Total charges (₹) for a buy + later sell of the given notionals."""
        brokerage = self.brokerage(buy_value) + self.brokerage(sell_value)
        turnover = buy_value + sell_value
        stt = self.stt_pct * turnover
        exch = self.exch_txn_pct * turnover
        sebi = self.sebi_pct * turnover
        stamp = self.stamp_pct * buy_value
        gst = self.gst_pct * (brokerage + exch + sebi)
        dp = self.dp_per_sell
        total = brokerage + stt + exch + sebi + stamp + gst + dp
        return {
            "brokerage": brokerage,
            "stt": stt,
            "exchange_txn": exch,
            "sebi": sebi,
            "stamp_duty": stamp,
            "gst": gst,
            "dp_charge": dp,
            "total": total,
        }

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "CostModel":
        if not data:
            return cls()
        allowed = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: float(v) for k, v in data.items() if k in allowed})
