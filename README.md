# Algotra

A local, self-hosted algorithmic-trading dashboard for **NSE + BSE cash equity**,
backed by Angel One's SmartAPI. FastAPI backend + React (Vite) frontend, run on
your own machine.

> **Safety first.** Paper trading is ON by default. No real orders are sent to
> the broker until you deliberately turn it off in a later phase. Backtesting
> (Phase 2) comes *before* any execution code exists.

## Build phases

| Phase | What | Status |
|------:|------|--------|
| 1 | Foundation + data layer (this) — scaffold, `make dev`, Angel login, NSE/BSE equity universe, dashboard | ✅ |
| 2 | Strategy + backtesting engine (30% / 15-day edge) with realistic costs | ✅ |
| 3 | Paper-trading execution engine (simulated) | ✅ |
| 4 | Live trading with a two-step confirmation gate | ✅ |
| 5 | Dashboard polish (monitoring, P&L, controls) | ✅ |

## Prerequisites

- Python 3.11+ and Node 18+ (`python3 --version`, `node --version`)
- GNU `make` (macOS: `xcode-select --install` if missing)
- An Angel One account with SmartAPI enabled (only needed to *log in* — the
  instrument universe downloads without any credentials)

## Quick start

```bash
cp .env.example .env      # fill in Angel One creds when you have them
make dev                  # installs deps on first run, then starts both servers
```

Then open **http://localhost:5173**.

- Backend API + interactive docs: http://localhost:8000/docs
- First run installs a Python venv and npm packages — give it a minute.

## Sign-in and two-factor authentication

Every `/api` route except `/api/health` requires you to be signed in, with 2FA.

1. **First run:** the backend writes a one-time setup code to
   `backend/.auth_setup_code` (readable only by you) and prints it in the log.
   Open the site, enter the code, and choose a username and a password of 10+ characters.
2. **Set up 2FA:** scan the QR code with any authenticator app and enter the
   6-digit code. You get **10 recovery codes**, each usable once if you lose
   your phone. They're shown only once, so save them.
3. **After that:** sign in with your password plus the 6-digit code.

How it's protected:
- Passwords are hashed with scrypt.
- Sessions use an HttpOnly, SameSite=Strict cookie; only a hash of the token is stored.
- A session expires after 12 h idle or 7 days at most.
- 5 wrong attempts lock the account for 15 min.
- A 2FA code can't be used twice.
- Changes need an `X-Requested-With: algotra` header, which blocks cross-site requests.

Locked out? Run these on this machine:

```bash
cd backend
.venv/bin/python scripts/auth_admin.py list
.venv/bin/python scripts/auth_admin.py reset-password <user>
.venv/bin/python scripts/auth_admin.py reset-2fa <user>     # re-enrol on next sign-in
.venv/bin/python scripts/auth_admin.py unlock <user>
.venv/bin/python scripts/auth_admin.py revoke-sessions <user>
```

Settings in `.env`:
- `AUTH_ENABLED` (default true)
- `AUTH_REQUIRE_2FA` (true)
- `AUTH_SESSION_IDLE_HOURS` (12)
- `AUTH_SESSION_MAX_DAYS` (7)
- `AUTH_COOKIE_SECURE`: set it to true if you serve the site over HTTPS.

Tests: `.venv/bin/python scripts/auth_test.py`.

## Phase 1 — how to verify

1. **`make dev` starts both servers.** You should see uvicorn on `:8000` and
   Vite on `:5173`, and the dashboard loads at http://localhost:5173.
2. **Instrument universe (no credentials needed).** Click **Refresh scrip
   master**. It downloads Angel One's public scrip master and filters it to
   NSE/BSE cash equity only. You should get roughly a few thousand listings and
   a "unique tradable names" count. Try a search like `RELIANCE` or `TCS`.
   - Sanity checks: results are only `NSE`/`BSE`, NSE symbols end in `-EQ`, and
     you see **no** futures/options, currency, or commodity rows.
3. **Broker login (needs `.env`).** Fill in `ANGEL_*` values, then click
   **Connect to Angel One**. "Connected" should flip to *Yes* and your account
   name appears. If the SDK isn't installed or creds are wrong, the panel shows
   a clear message instead of crashing.

Verify the API directly if you prefer:

```bash
curl -s localhost:8000/api/health
curl -s -X POST localhost:8000/api/instruments/refresh
curl -s "localhost:8000/api/instruments/search?q=RELIANCE"
```

## Phase 2 — backtesting (how to verify)

The **Backtest** tab tests whether the 30%/15-day edge survives real costs,
*before* any order logic exists.

Offline engine check (no login needed):

```bash
cd backend && .venv/bin/python scripts/backtest_demo.py    # synthetic data
.venv/bin/python scripts/smoke_test.py                     # full Phase 1-2 checks
```

On real data:

1. **Build the data cache** — connect to Angel One first, then use the Backtest
   tab's *Build cache* button (start with ~100 NSE symbols) or the CLI:
   ```bash
   cd backend && .venv/bin/python scripts/build_cache.py --limit 300 --years 3 --exchange NSE
   ```
   Angel's historical API is throttled (~3 req/s), so 300 symbols ≈ a few minutes.
   The cache is resumable — re-running skips symbols already fetched.
2. **Run a backtest** from the Backtest tab. Presets:
   - *Momentum — buy +30%/15d* (tradable, long)
   - *Reversion — fade +30%/15d* (research-only; you can't short cash delivery)
   - *Bounce — buy −30%/15d* (tradable, long)
3. Read the **verdict**: green = positive net of costs, red = the edge dies once
   costs are paid. The **avg gross vs avg net** gap and **avg cost (bps)** are the
   whole point of this phase.

### Cost model (per round trip, delivery)

Brokerage (min of ₹20 / 0.1%), STT 0.1% both sides, exchange txn, SEBI fee,
stamp duty 0.015% (buy), 18% GST, ₹15 DP on sell — plus price slippage on entry
and exit. All configurable in [costs.py](backend/app/strategy/costs.py).

> The synthetic demo numbers are a *mechanics* check, not the real edge. The real
> verdict only comes from a backtest on cached Angel One data.

## Phase 3 — paper trading (how to verify)

The **Paper** tab is a forward-stepping simulator: it replays cached history one
trading day at a time — signals → pending buys → **next-day-open fills** →
time-based exits — exactly like the backtest. Nothing ever hits the broker.

1. Build a data cache (see Phase 2), then open the **Paper** tab.
2. Set capital / params and click **Initialize paper account**.
3. **Step +1 / +20 / Run to end** to advance. Watch cash, equity, open
   positions and closed trades update, and the equity curve grow.
4. In real daily use: refresh the cache each evening and **Step +1** once — the
   sim advances a day, filling the prior day's signals at today's open.

Offline check (no login, synthetic data): `scripts/smoke_test.py` exercises the
paper engine end to end.

## Phase 4 — live trading (the safety gate)

Live placement is **manual/assisted**: the system suggests signals, but a human
places and confirms every order. An order reaches the broker only when ALL of
these hold — otherwise it is simulated (never silently sent):

1. `PAPER_TRADING=false` in `.env` (master switch; default true) + restart
2. Live mode **armed** — type `ENABLE LIVE TRADING` in the Live tab (step 1)
3. The specific order **confirmed** (step 2)
4. Passes guardrails: ≤ ₹100k/order, ≤ 20 orders/day, NSE/BSE + universe only
5. Broker session connected

Arm state is in-memory and auto-expires after 15 min; a restart or the **DISARM
kill switch** reverts instantly to simulated-only.

**Verify (stays in paper):** open the **Live** tab — the banner shows PAPER and
arming is blocked. Place a confirmed order for a real symbol (use the signal
**Prepare** button, or an exact symbol like `TCS-EQ`) — it logs as SIMULATED.
Over-value / unconfirmed / unknown-symbol orders are REJECTED. `scripts/smoke_test.py`
also drives the live path against a **mock** broker (no real order is ever sent).

**To actually go live (only when ready):** set `PAPER_TRADING=false`, restart,
Connect, **Arm**, then place + confirm each order.

## Phase 5 — dashboard polish

- **Overview** tab (the landing page): one-glance status — broker, mode, universe,
  data cache — plus the paper portfolio (equity, return, realized/unrealized P&L,
  win rate) with a break-even equity curve, and recent orders. Cards are clickable
  shortcuts; the page live-refreshes every 5s.
- Equity curves (Overview, Paper, Backtest) show a dashed **break-even line** at
  starting capital.

## Screening — cheap stocks + promoter / FII / DII (via Screener.in)

Angel's API carries **no fundamentals**, so shareholding filters come from
**Screener.in**. It has no API and prohibits scraping, so the flow is
export → import (Screener does the fundamental filtering; Algotra trades the list):

1. On [screener.in](https://www.screener.in), create a screen with the query:
   ```
   Current price < 100 AND
   Promoter holding > 50 AND
   ( FII > 10 OR DII > 10 )
   ```
2. Run it → **Export to Excel** → save as **CSV**. Add an *NSE Code* column if you
   can; it makes matching to Angel symbols reliable (name-only matching is fuzzy).
3. Import the screened list:
   ```bash
   cd backend && .venv/bin/python scripts/import_screener.py ~/Downloads/screen.csv --replace
   ```
4. Cache candles for just those names, then backtest the screen:
   ```bash
   .venv/bin/python scripts/build_cache.py --screened --years 3
   ```
   In the **Backtest** tab: set **Max price ₹100** and tick **Only screened stocks**
   (FII ≥ X **or** DII ≥ X). The **price ≤ ₹100** filter also works standalone,
   straight from the cache, with no import needed.

The cache builder now retries with backoff on Angel's rate limits and skips junk
`…TEST` scrips.

## Data freshness notes

- **BSE ticker fallback.** Yahoo stopped serving many BSE numeric codes
  (`513528.BO`) but still serves the symbol form (`GLITTEKG.BO`). The daily
  update tries both and remembers whichever works; each stock's download window
  is sized to its own gap.
- **Stale prices.** A stock whose newest bar is more than 7 days behind the
  market is flagged **STALE** (verdict "Stale price") and never counts as
  buy-grade.
- **Splits and bonuses.** Yahoo re-adjusts a stock's whole history after a
  split, which leaves the stored bars in a different price scale. The daily
  update compares Yahoo's close with the stored close for the same day. On a
  mismatch of more than 5%, it re-downloads that stock's full history.
  `updater.repair_corporate_actions()` does the same in bulk.
- **Data issue.** A day-to-day jump below 0.6× or above 1.7× in the last year
  that Yahoo itself never adjusted is flagged **DATA?**, with the verdict
  "Data issue". It is never marked buy-grade, so it can't read as a real crash
  or breakout.
- **New listings are not added automatically.** Refresh the stock list
  (Universe tab) and pull history (`scripts/build_cache_yf.py`) by hand.

## Possible future refinements (not built)

- Universe quality: liquidity / traded-value ranking and point-in-time membership
  to cut survivorship bias in backtests.
- Optional stop-loss / target exits; a daily auto-scan scheduler.
- Live position/exit tracking (today the live path logs orders, not a full book).
- Order symbols must be the exact trading symbol (e.g. NSE `TCS-EQ`) — use the
  signal **Prepare** button or Universe search.

## Before any *live* order later works

- Whitelist your machine's **static IP** with Angel One.
- Register your **Strategy ID** with Angel One.

## Project layout

```
backend/            FastAPI app
  app/
    config.py       settings from .env
    database.py     SQLAlchemy + SQLite
    models.py       Instrument table
    broker/
      angel.py      SmartAPI login wrapper (graceful if SDK/creds missing)
      scrip_master.py  download + NSE/BSE equity filter
    services/       instrument universe logic
    api/            REST routes (/api/health, /broker, /instruments)
frontend/           React + Vite + Tailwind dashboard
Makefile            setup / dev / clean
.env.example        copy to .env
```
