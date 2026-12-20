"""Thin wrapper around Angel One's SmartAPI.

Design goals:
  - Never crash the app if the SDK isn't installed or credentials are missing.
    `status()` always returns a plain dict describing what's wrong so the
    dashboard can guide the user.
  - Login uses a time-based OTP generated locally from the TOTP secret.
"""

from __future__ import annotations

import threading
from datetime import datetime
from typing import Optional

import pyotp

from ..config import get_settings

try:  # SDK is optional (see requirements-broker.txt)
    from SmartApi import SmartConnect  # type: ignore
except Exception:  # pragma: no cover - import guard
    SmartConnect = None  # type: ignore


class AngelClient:
    def __init__(self) -> None:
        self._smart = None
        self._connected = False
        self._last_login: Optional[datetime] = None
        self._profile: Optional[dict] = None
        self._error: Optional[str] = None
        self._lock = threading.Lock()

    def status(self) -> dict:
        s = get_settings()
        return {
            "sdk_installed": SmartConnect is not None,
            "configured": s.angel_configured,
            "connected": self._connected,
            "last_login": self._last_login.isoformat() if self._last_login else None,
            "profile_name": (self._profile or {}).get("name"),
            "error": self._error,
            "paper_trading": s.paper_trading,
        }

    def connect(self) -> dict:
        with self._lock:
            self._error = None
            s = get_settings()

            if SmartConnect is None:
                self._error = (
                    "smartapi-python is not installed. Run "
                    "`pip install -r requirements-broker.txt`."
                )
                return self.status()

            if not s.angel_configured:
                self._error = "Angel One credentials are not set in .env."
                return self.status()

            try:
                self._smart = SmartConnect(api_key=s.angel_api_key)
                otp = pyotp.TOTP(s.angel_totp_secret).now()
                data = self._smart.generateSession(
                    s.angel_client_code,
                    s.angel_pin,
                    otp,
                )
                if not data or not data.get("status"):
                    self._connected = False
                    self._error = (data or {}).get("message") or "Login failed."
                    return self.status()

                try:
                    refresh = data["data"]["refreshToken"]
                    prof = self._smart.getProfile(refresh)
                    self._profile = (prof or {}).get("data")
                except Exception:
                    self._profile = None

                self._connected = True
                self._last_login = datetime.utcnow()
            except Exception as exc:  # network / auth / SDK errors
                self._connected = False
                self._error = str(exc)

            return self.status()

    def get_candles(
        self, exchange: str, symboltoken: str, interval: str, fromdate: str, todate: str
    ):
        """Passthrough to SmartAPI getCandleData. Used from Phase 2 onward."""
        if not self._connected or self._smart is None:
            raise RuntimeError("Not connected to Angel One.")
        return self._smart.getCandleData(
            {
                "exchange": exchange,
                "symboltoken": symboltoken,
                "interval": interval,
                "fromdate": fromdate,
                "todate": todate,
            }
        )

    def place_order(
        self,
        *,
        tradingsymbol: str,
        symboltoken: str,
        exchange: str,
        transactiontype: str,        # BUY | SELL
        quantity: int,
        ordertype: str = "MARKET",   # MARKET | LIMIT
        producttype: str = "DELIVERY",
        price: float = 0.0,
        variety: str = "NORMAL",
        duration: str = "DAY",
    ) -> str:
        """Place a REAL order via SmartAPI. Callers must enforce the safety gate
        (paper flag off + armed + confirmed) BEFORE calling this. Returns the
        broker order id."""
        if not self._connected or self._smart is None:
            raise RuntimeError("Not connected to Angel One.")
        params = {
            "variety": variety,
            "tradingsymbol": tradingsymbol,
            "symboltoken": symboltoken,
            "transactiontype": transactiontype,
            "exchange": exchange,
            "ordertype": ordertype,
            "producttype": producttype,
            "duration": duration,
            "price": str(price or 0),
            "squareoff": "0",
            "stoploss": "0",
            "quantity": str(quantity),
        }
        resp = self._smart.placeOrder(params)
        # SDK returns either the order id string or a dict envelope.
        if isinstance(resp, dict):
            if not resp.get("status", True):
                raise RuntimeError(resp.get("message") or "Order rejected by broker.")
            data = resp.get("data") or {}
            return str(data.get("orderid") or resp.get("orderid") or "")
        return str(resp)

    def get_holdings(self) -> list[dict]:
        """Real demat holdings via SmartAPI holding()."""
        if not self._connected or self._smart is None:
            raise RuntimeError("Not connected to Angel One.")
        resp = self._smart.holding()
        return (resp or {}).get("data") or []

    def get_ltp_batch(self, exchange_tokens: dict) -> dict:
        """exchange_tokens: {'NSE': [tok,...], 'BSE': [...]} -> {token: ltp}.
        Chunks by 50 (getMarketData limit) and tolerates partial failures."""
        if not self._connected or self._smart is None:
            raise RuntimeError("Not connected to Angel One.")
        out: dict = {}
        for exch, tokens in exchange_tokens.items():
            for i in range(0, len(tokens), 50):
                chunk = tokens[i:i + 50]
                try:
                    resp = self._smart.getMarketData("LTP", {exch: chunk})
                    for d in (resp.get("data") or {}).get("fetched", []):
                        tok = str(d.get("symbolToken") or d.get("symboltoken") or "")
                        ltp = d.get("ltp")
                        if tok and ltp:
                            out[tok] = float(ltp)
                except Exception:  # noqa: BLE001 - skip failed chunk
                    continue
        return out

    def get_funds(self) -> dict:
        """Funds / RMS limits (available cash) via SmartAPI rmsLimit()."""
        if not self._connected or self._smart is None:
            raise RuntimeError("Not connected to Angel One.")
        resp = self._smart.rmsLimit()
        return (resp or {}).get("data") or {}


# Single shared instance for the app process.
angel_client = AngelClient()
