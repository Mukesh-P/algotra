"""Offline smoke test (Phases 1-2) — no network or broker credentials required.

Uses an isolated temp database so it never touches your real algotra.db.
Run:  cd backend && .venv/bin/python scripts/smoke_test.py
"""

import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

# Isolate the DB BEFORE importing app (settings are cached at first import).
_TMP = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_TMP.close()
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP.name}"
os.environ["AUTH_ENABLED"] = "false"   # sign-in is covered by scripts/auth_test.py

from app.broker.scrip_master import _is_cash_equity, _to_float, _to_int  # noqa: E402
from backtest_demo import make_synthetic  # noqa: E402


def test_filter() -> None:
    keep_nse = {"symbol": "RELIANCE-EQ", "name": "RELIANCE", "expiry": "",
                "instrumenttype": "", "exch_seg": "NSE", "tick_size": "5.000000",
                "lotsize": "1", "token": "2885"}
    keep_bse = {"symbol": "RELIANCE", "name": "RELIANCE", "expiry": "",
                "instrumenttype": "", "exch_seg": "BSE", "tick_size": "5.000000",
                "lotsize": "1", "token": "500325"}
    drops = [
        {"symbol": "X30JAN253000CE", "expiry": "30JAN2025", "instrumenttype": "OPTSTK", "exch_seg": "NFO"},
        {"symbol": "X-FUT", "expiry": "30JAN2025", "instrumenttype": "FUTSTK", "exch_seg": "NSE"},
        {"symbol": "USDINR", "expiry": "", "instrumenttype": "FUTCUR", "exch_seg": "CDS"},
        {"symbol": "GOLD", "expiry": "", "instrumenttype": "FUTCOM", "exch_seg": "MCX"},
        {"symbol": "NIFTY", "expiry": "", "instrumenttype": "AMXIDX", "exch_seg": "NSE"},
        {"symbol": "SOMEINDEX", "expiry": "", "instrumenttype": "", "exch_seg": "NSE"},
    ]
    assert _is_cash_equity(keep_nse) and _is_cash_equity(keep_bse)
    assert all(not _is_cash_equity(d) for d in drops)
    assert _to_float("5.000000") == 0.05 and _to_int("1") == 1
    print("  filter:       PASS")


def test_api() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        assert c.get("/api/health").json()["paper_trading"] is True
        assert c.get("/api/broker/status").json()["connected"] is False
        assert set(c.get("/api/instruments/summary").json()) == {"total", "nse", "bse", "universe"}
        assert c.get("/api/backtest/presets").json()["presets"]
    print("  api:          PASS")


def test_backtest_api() -> None:
    import numpy as np
    from fastapi.testclient import TestClient

    from app.database import SessionLocal
    from app.main import app
    from app.models import Candle

    data = make_synthetic(n_symbols=30, n_days=500, seed=3)
    db = SessionLocal()
    rows = []
    for symbol, d in data.items():
        close = np.asarray(d["close"])
        open_ = np.asarray(d["open"])
        for i, date in enumerate(d["dates"]):
            rows.append(Candle(token=symbol, exchange="NSE", symbol=symbol, date=date,
                               open=float(open_[i]), high=float(close[i]),
                               low=float(close[i]), close=float(close[i]), volume=0))
    db.bulk_save_objects(rows)
    db.commit()
    db.close()

    with TestClient(app) as c:
        assert c.get("/api/backtest/data/status").json()["symbols"] == 30
        r = c.post("/api/backtest/run", json={"side": "long", "direction": "up"}).json()
        assert r["summary"] and r["summary"]["n_trades"] > 0, r
        assert r["summary"]["avg_net_ret"] < r["summary"]["avg_gross_ret"]
        assert r["equity_curve"]
    print("  backtest api: PASS")


def test_screen() -> None:
    from fastapi.testclient import TestClient

    from app.database import SessionLocal
    from app.main import app
    from app.models import Fundamentals

    db = SessionLocal()
    for i in range(5):
        db.add(Fundamentals(symbol=f"SYN{i:03d}", exchange="NSE",
                            promoter_pct=60.0, fii_pct=12.0, dii_pct=3.0))
    db.commit()
    db.close()

    with TestClient(app) as c:
        assert c.get("/api/backtest/screen/status").json()["loaded"] >= 5
        r = c.post("/api/backtest/run", json={
            "side": "long", "direction": "up", "use_screen": True,
            "min_promoter": 50, "min_fii": 10, "min_dii": 10, "max_price": 5000,
        }).json()
        assert "screened" in (r.get("note", "")).lower(), r
        assert r["params"]["max_price"] == 5000, r
    print("  screen:       PASS")


def test_paper_api() -> None:
    """Reuses the synthetic candles inserted by test_backtest_api."""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        r = c.post(
            "/api/paper/reset",
            json={"capital": 1_000_000, "max_positions": 8, "holding_days": 15,
                  "threshold": 0.30, "lookback": 15},
        ).json()
        assert r["initialized"] and r["cash"] == 1_000_000, r

        st = c.post("/api/paper/step", json={"to_end": True}).json()["state"]
        assert st["n_trades"] > 0, st
        assert st["equity_curve"], st
        assert st["starting_capital"] == 1_000_000
        # cash + holdings must equal reported equity
        assert abs(st["cash"] + st["holdings_value"] - st["equity"]) < 1.0, st
    print("  paper api:    PASS")


def test_overview() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        o = c.get("/api/overview").json()
        assert set(o) >= {"broker", "universe", "data", "paper", "live", "orders"}, o
        assert "guardrails" in o["live"]
    print("  overview:     PASS")


def test_live_gate() -> None:
    """Verifies the safety gate. Uses a MOCK broker so no real order is ever sent."""
    from fastapi.testclient import TestClient

    from app import live_state
    from app.broker.angel import angel_client
    from app.config import get_settings
    from app.database import SessionLocal
    from app.main import app
    from app.models import Instrument

    # An instrument must exist in the universe for orders to validate.
    db = SessionLocal()
    if not db.query(Instrument).filter_by(symbol="SYN000", exchange="NSE").first():
        db.add(Instrument(token="SYN000", symbol="SYN000", name="SYN000",
                          exchange="NSE", lot_size=1, tick_size=0.05))
        db.commit()
    db.close()

    with TestClient(app) as c:
        # ── paper mode (default) blocks live ──────────────────────────
        st = c.get("/api/live/status").json()
        assert st["paper_trading"] and not st["can_arm"] and not st["live_ready"], st
        assert c.post("/api/live/arm", json={"confirm": "ENABLE LIVE TRADING"}).json()["armed"] is False
        r = c.post("/api/live/order", json={"symbol": "SYN000", "exchange": "NSE", "side": "BUY", "qty": 10, "confirm": True}).json()
        assert r["ok"] and r["mode"] == "paper" and r["order"]["status"] == "SIMULATED", r
        # unconfirmed / guardrail / unknown symbol all rejected
        assert not c.post("/api/live/order", json={"symbol": "SYN000", "side": "BUY", "qty": 10, "confirm": False}).json()["ok"]
        assert "guardrail" in c.post("/api/live/order", json={"symbol": "SYN000", "side": "BUY", "qty": 1_000_000, "confirm": True}).json()["error"].lower()
        assert "universe" in c.post("/api/live/order", json={"symbol": "NOPE", "side": "BUY", "qty": 1, "confirm": True}).json()["error"].lower()

    # ── live mode with a MOCK broker ──────────────────────────────────
    os.environ["PAPER_TRADING"] = "false"
    get_settings.cache_clear()
    calls: list = []
    angel_client._connected = True
    original = angel_client.place_order
    angel_client.place_order = lambda **kw: (calls.append(kw), "FAKE123")[1]
    try:
        with TestClient(app) as c:
            assert c.get("/api/live/status").json()["can_arm"] is True
            assert c.post("/api/live/arm", json={"confirm": "wrong"}).json()["armed"] is False
            assert c.post("/api/live/arm", json={"confirm": "ENABLE LIVE TRADING"}).json()["live_ready"] is True
            r = c.post("/api/live/order", json={"symbol": "SYN000", "side": "BUY", "qty": 10, "confirm": True}).json()
            assert r["ok"] and r["mode"] == "live" and r["order"]["broker_order_id"] == "FAKE123", r
            assert len(calls) == 1
            c.post("/api/live/disarm")
            assert c.post("/api/live/order", json={"symbol": "SYN000", "side": "BUY", "qty": 10, "confirm": True}).json()["mode"] == "paper"
    finally:
        angel_client.place_order = original
        angel_client._connected = False
        os.environ.pop("PAPER_TRADING", None)
        get_settings.cache_clear()
        live_state.disarm()
    print("  live gate:    PASS")


if __name__ == "__main__":
    try:
        test_filter()
        test_api()
        test_backtest_api()
        test_screen()
        test_paper_api()
        test_overview()
        test_live_gate()
        print("Phases 1-5 + screening smoke test: ALL PASS")
    finally:
        os.unlink(_TMP.name)
