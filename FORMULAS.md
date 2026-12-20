# Algotra — Formulas & Scoring Reference

Every formula, factor, threshold, and cost model used in the project, with the
source file for each. Two scoring worlds run in parallel:

- **Indian equities** (NSE + BSE): the **Final** score (default) and a simpler **Momentum** score.
- **Global (US)**: a **technical-only** score (no fundamentals available).

> ⚠️ Honest caveat baked into the whole project: a high score means "strong on
> these factors *relative to peers, right now*" — **not** a prediction. Backtesting
> showed no ruleset here reliably beats buy-and-hold after realistic costs. Treat
> everything below as a research/ranking signal.

---

## 1. Technical indicators
`backend/app/services/hybrid.py`

**EMA (exponential moving average), span *N*:**
```
α = 2 / (N + 1)
EMA[0] = x[0]
EMA[i] = α·x[i] + (1 − α)·EMA[i−1]
```

**RSI (Wilder, 14):**
```
avgUp, avgDn = Wilder-smoothed averages of up/down closes
RS  = avgUp / avgDn
RSI = 100 − 100 / (1 + RS)
```

**ATR (Wilder, 14):**
```
TR  = max( Hₜ−Lₜ ,  |Hₜ−Cₜ₋₁| ,  |Lₜ−Cₜ₋₁| )
ATR = Wilder-smoothed mean of TR
atr_pct = ATR / price
```

**ADX (14):**
```
+DM, −DM  from directional highs/lows
+DI = 100·smooth(+DM)/smooth(TR) ,  −DI = 100·smooth(−DM)/smooth(TR)
DX  = 100·|+DI − −DI| / (+DI + −DI)
ADX = mean(DX)  over the trailing window
```

**Beta (vs benchmark):** OLS slope of the stock's daily returns against the
benchmark's over the trailing ~250 sessions (NIFTY for India, S&P 500 for US):
```
β = Cov(rₛ, r_bench) / Var(r_bench)
```

---

## 2. Technical factors (boolean/derived inputs)
`hybrid.py :: technical_factors` — needs ≥210 daily bars.

| Factor | Definition |
|---|---|
| `above_stack` | `price > EMA50 > EMA200` (uptrend stack) |
| `ema50_rising` | `EMA50[today] > EMA50[6 bars ago]` |
| `near_high` | `price ≥ 0.95 × (252-day high)` |
| `vol_spike` | `volume[today] > 2 × mean(volume, 20d)` |
| `breakout` | `price ≥ max(close over prior 60 bars)` |
| `atr_pct` | `ATR14 / price` |
| `ret6m` | `price / close[126 bars ago] − 1` |
| `below_ema50` | `price < EMA50` (exit trigger) |

**RS-rank** (relative strength): cross-sectional percentile (0–100) of each
stock's `ret6m` across the scored universe.

---

## 3. Final score — the unified model (default)
`hybrid.py :: score_stock` · 100 points, **un-normalized** (a missing factor
earns 0, so reaching buy-grade needs the data present *and* strong).

```
FINAL = Trend(20) + Momentum(15) + Quality(15) + Ownership(15)
      + Value(10) + Growth(10) + Risk(10) + RS-rank(5)
```

**Trend — 20** (Seykota: ride established uptrends)
```
+7  above_stack (price > EMA50 > EMA200)
+5  EMA50 rising
+4  ADX > 25
+4  RS-rank ≥ 80
```

**Momentum — 15** (O'Neil / Darvas: buy strength near highs on volume)
```
+5  near 52-week high
+4  volume spike
+3  breakout
+3  RSI in 60–75
```

**RS-rank — 5** (Simons: cross-sectional statistical rank)
```
5 × RS-rank / 100
```

**Risk — 10** (Dalio: prefer calm, low-beta names)
```
+6  beta < 1.2
+4  atr_pct < 0.04
```

**Quality — 15** (Buffett: profitability, low leverage, growing earnings)
```
+8  ROE > 20     (or +4 if ROE > 12)
+4  D/E < 0.5
+3  profit_growth > 0
```

**Value — 10** (Greenblatt magic-formula + the P/E gate)
```
+4  0 < P/E ≤ 15
+3  ROCE > 20
+3  PEG < 1.5          where PEG = P/E ÷ profit_growth
```

**Growth — 10** (Lynch: sales & earnings growth, reasonable PEG)
```
+4  sales_growth > 15%
+3  profit_growth > 20%
+3  PEG < 1.5
```

**PEG — forward definition (preferred when estimates exist)**
```
                 FY27 P/E
P/E ÷ Growth = ───────────────────────      FY27–29 EPS CAGR = (EPS_FY29 / EPS_FY27)^(1/2) − 1
               FY27–29 EPS CAGR (%)          (percentage number, e.g. 20 for 20%)
```
`hybrid.eps_cagr_pct()` + `hybrid.peg_forward()`. Used automatically when a
fundamentals row carries `fy27_pe` and either `eps_cagr_27_29` or `eps_fy27`+
`eps_fy29`; otherwise the trailing proxy (`P/E ÷ profit_growth`) is used. No
forward-estimate source is wired in yet, so today every stock takes the trailing
branch — the forward path activates the moment those fields are populated.

**Ownership — 15** (your ownership screens, unified)
```
+4  pledge == 0
+4  FII ≥ 10  OR  DII ≥ 10
+7  promoter ≥ 50  OR  (FII + DII) ≥ 25
```

---

## 4. Momentum score — the simpler model
`backend/app/services/scoring.py` · cross-sectional z-scores, centered at 100.

**Factors** (`_factors`), from daily closes:
```
momentum = mean( ret(21d), ret(63d), ret(126d) )          # blended 1m/3m/6m
trend    = mean( close/SMA50 − 1 , close/SMA200 − 1 )
quality  = mean(daily ret) / std(daily ret)  over ~64d    # Sharpe-like
growth   = mean(available 3yr sales & profit growth)       # from fundamentals
```

**Composite & score** (z = cross-sectional z-score over the universe):
```
composite = 0.35·z(momentum) + 0.20·z(trend) + 0.15·z(quality) + 0.30·z(growth)
score     = 100 + 15 · composite
```
`+15` bonus added if the stock is ★ Recommended (see §6).

---

## 5. Analyst rating bands
`scoring.py :: rating(score, mode)` — same words, different cutoffs per model.

| Rating | Final score | Momentum score |
|---|---|---|
| **Strong Buy** | ≥ 78 | ≥ 125 |
| **Buy** | 64 – 78 | 110 – 125 |
| **Hold** | 52 – 64 | 100 – 110 |
| **Neutral** | 40 – 52 | 88 – 100 |
| **Avoid** | < 40 | < 88 |

---

## 6. ★ Recommended flag
`hybrid.py` / `scoring.py` — institutionally-backed, no red flags:
```
recommended = (promoter < 40)  AND  (FII + DII ≥ 25)  AND  (pledge == 0)
```
Unknown pledge (None) → **not** recommended (strict).

---

## 7. Quality screen — the one that survived backtesting
`scoring.py :: is_quality` · the Scanner's "★ Quality only" filter.
```
quality = (ROE ≥ 15)  AND  (pledge == 0)
          AND ( (FII + DII ≥ 10)  OR  (promoter ≥ 50) )
```
Missing data fails (strict). In walk-forward tests this was the **only** screen
that beat NIFTY out-of-sample — but partly on hindsight fundamentals, so treat
as a best-justified watchlist, not a guarantee.

---

## 8. Named strategies A / B / C
`scoring.py :: passes_strategy` — hard fundamental screens.
```
A  Balanced       : FII ≥ 10  AND  DII ≥ 10  AND  promoter ≥ 50  AND  0 < P/E ≤ 15
B  High promoter  : promoter ≥ 70  AND  0 < P/E ≤ 15
C  High institnl. : FII ≥ 30  AND  DII ≥ 20  AND  0 < P/E ≤ 15
```
(Strategy A's "executable order book" condition has no data source — verify manually.)

---

## 9. Global (US) score — technical only
`backend/app/services/global_scanner.py :: _score` · normalized 0–100 (no
fundamentals exist for US), S&P 500 as the market-regime benchmark.

```
GLOBAL = Trend(40) + Momentum(30) + RS-rank(15) + Risk(15)

Trend 40:    +15 above_stack   +10 EMA50 rising   +8 ADX>25   +7 RS-rank≥80
Momentum 30: +10 near_high     +8 vol_spike       +6 breakout +6 RSI 60–75
RS-rank 15:  15 × RS-rank/100
Risk 15:     +9 beta<1.2       +6 atr_pct<0.04
```
Ratings reuse the Final-score bands (§5).

---

## 10. Paper entry/exit engine
`backend/app/services/autopaper.py` — trades the Final score, fully simulated.

**Entry gate (market regime):** new buys blocked when **NIFTY < its 200-EMA**
(`hybrid.market_ok()`); overridable per-trade.

**Exit ladder** — auto-sell if **any** fires:
```
1. Stop-loss     : return ≤ −8%              (STOP_LOSS = −0.08)
2. Trend break   : price < EMA50  OR  ADX < 20   (EXIT_ADX = 20)
3. Score decay   : Final score < 50          (EXIT_SCORE = 50)
```
After an exit, the engine suggests the top buy-grade replacement.

---

## 11. Holdings averaging-down engine (martingale — high risk)
`backend/app/services/holdings.py` — on **real** demat holdings, alert + confirm each.
```
At −50% from average buy price → recommend adding 50% of invested amount
At −80% from average buy price → recommend adding 30% of invested amount

add_qty = floor( add_frac × invested / LTP )
```
Each tranche fires at most **once per down-leg**; both re-arm only when the
position returns to profit. No cash → blocked (shows the shortfall).

---

## 12. Backtest cost model (realistic Indian delivery stack)
`backend/app/strategy/costs.py` — charged on every simulated round-trip.

```
brokerage    = min(₹20, 0.10% × order_value)     per order (buy + sell)
STT          = 0.10% × (buy_value + sell_value)
exchange txn = 0.00297% × turnover
SEBI fee     = 0.0001% × turnover
stamp duty   = 0.015% × buy_value                (buy side only)
GST          = 18% × (brokerage + exch_txn + SEBI)
DP charge    = ₹15 per sell
```

**Price-tiered slippage** (`strategy/backtest.py :: _slip_for`) — cheap = illiquid = worse fills:
```
price ≥ ₹500 → 15 bps      ₹100–200 → 60 bps      < ₹20 → 250 bps
₹200–500     → 35 bps      ₹20–100  → 120 bps
```

---

## 13. Event-driven ruleset backtest
`backend/scripts/backtest_final.py` — the honest walk-forward test.

- **Entry universe:** `above_stack` AND `ret6m > 0` AND 20-day median ₹ turnover ≥ floor (default ₹1 cr).
- **Rank:** technical core (trend + near-high + RS-rank), cross-sectional.
- **Market gate:** only buy when NIFTY > 200-EMA.
- **Exit:** stop-loss −8%, or trailing-stop from peak, or trend break (price < EMA50).
- **Fills:** next trading day's **open** (no same-close look-ahead).
- **Metrics:** CAGR, max drawdown, in-sample vs **out-of-sample** split, per-year returns, vs NIFTY buy-&-hold.

**Known limitations:** survivorship bias (only currently-listed stocks in the
cache); fundamentals are a *current* snapshot, not point-in-time, so the
fundamental half can't be honestly backtested.

---

### Data sources
- **yfinance** — 12-yr daily OHLCV cache (NSE `.NS`, BSE `token.BO`, US bare ticker), and company profile/market cap.
- **Angel One SmartAPI** — live LTP, real holdings, order placement.
- **Screener.in** — fundamentals (P/E, ROE, ROCE, promoter/FII/DII/public/others, growth, pledge). India only.
- **Finology Ticker** — ace/superstar investor holdings, from mandatory quarterly ≥1% shareholding disclosures (`ticker.finology.in/investor/<slug>`).

---

## 14. Entry & exit discipline — "where to buy and where to sell"
`hybrid.py :: entry_zone` — on the Final/hybrid rows. Solves "it recommends buying
when the price is already high" by anchoring a buy level to trend support, and adds
explicit exit levels. **Risk management, not a predictor** — a strong stock may
never pull back. (Implements the buildable parts of edits.txt §27–34.)
```
ATR        = atr_pct × price                       (reuses the existing ATR14)
buy_price  = EMA20 × 1.03          # pay no more than this (~3% over the 20-EMA)
ideal_buy  = EMA20                 # sweet-spot pullback entry
target_price = max(52w-high, price + 3·ATR)        # exit-on-gain
stop_price   = min(EMA50 × 0.97, price − 2·ATR)     # exit-on-loss
extension_atr = (price − EMA20) / ATR              # how far it has already run (§28)
R:R (RRR)   = (target_price − price) / (price − stop_price)   # at the current price
in_buy_zone = price ≤ buy_price
anti_chase  = extension_atr > 3   OR   price > buy_price × 1.10        (§34)
buy_ready   = rating ∈ {Buy, Strong Buy}  AND in_buy_zone AND uptrend AND not anti_chase
```
Surfaced in the Scanner: per-row **✓** (in zone) / **▲** (extended) cue, a **✓ Buy-ready**
filter, and an **Entry & exit** panel (Buy ≤ · target · stop · R:R) in the ⓘ modal.

---

## 15. Ace-investor overlay (badge only)
`ace_investors.py` — 28 tracked names; holdings scraped from Finology (§ data sources)
into the `ace_holdings` table (per-investor replace; refreshed ≤weekly by
`scripts/daily_update.py`, quarterly is enough). A stock is badged **★/ACE** if a
tracked investor holds it. No holdings are ever guessed — the badge is off until a
real disclosure is scraped. Shown on both the Scanner (full universe) and Tragent board.

---

## 16. News Intelligence (NIS) — LIVE (edits.txt §14–17)
`news_intel.py` · a live headline-materiality signal from **free** sources.
```
sources : Google News RSS (per-stock, when:7d — works anywhere) [primary]
          BSE official announcements API                         [best-effort]
per item: materiality m ∈ [−100,+100]   (regex map of order-win/acquisition/
                                          buyback/pledge/loss/downgrade/…)
          recency        = exp(−age_days / 7)   # stale news decays to ~0
relevance: item counts only if the title names the company (kills roundups)
NIS  = min(100, max|m|·recency · (0.6 + 0.4·min(1, material_count/3)))
dir  = sign( Σ m·recency )  → BULLISH / BEARISH / NEUTRAL
```
On-demand per stock (`/scanner/news`, cached ~10 min → live but not hammering),
shown in the Scanner ⓘ modal as **"📣 News intelligence · live"**. The BSE
universe feed is background-warmed every ~5 min but returns empty off-India
(BSE geo/IP-filters non-India hosts) — it lights up in an India deployment.
**A live materiality heuristic, not a validated predictor.**

## 17. Still deferred — Social / Rumour (edits.txt §18–24, 35–39)
**Not built — no dependable *free* source.** Social (SIS), Rumour (RCS),
Independent-Confirmation (IC) and source Historical-Accuracy (HA), and the combined
Early-Opportunity (EOS), need X / Reddit / Stocktwits / Xueqiu / Weibo streams:
X's API is now **paid**, Reddit's free tier is thin/noisy for Indian small-caps, and
China social is inaccessible. **Commodity Impact (CIS §25–26)** is already largely
served by Tragent's commodity drivers. Building these honestly needs those feeds first.
