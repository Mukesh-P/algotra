# Tragent → Algotra integration

Algotra **pulls** a per-sector macro stance from [Tragent](../Tragent) and can
tilt its composite score toward sectors Tragent favours.

## Current state: connected, in SHADOW mode

```
TRAGENT_ENABLED=true
TRAGENT_URL=http://localhost:8100
TRAGENT_MODE=shadow      # ← records the tilt; does NOT apply it
```

In shadow mode every scored row gains these fields and **`score` is untouched**:

| Field | Meaning |
|---|---|
| `tragent_tilt` | Score points Tragent would add or subtract |
| `tragent_sector` | Which sector it mapped the symbol to |
| `tragent_stance` | tailwind / headwind / neutral |
| `score_without_tragent` | The score as computed today |
| `score_with_tragent` | What it *would* be if active |

That lets you grade the idea on live data before it can affect anything.

## Why shadow, and not just on

Tragent's own walk-forward test found its sector ranking has **no demonstrated
predictive power** — information coefficient ≈ 0 to −0.06 over 5–30 day
horizons, hit rate ~45%. The individual driver→sector *mechanisms* calibrate
well (~91% sign agreement against realised prices), but the assembled ranking is
unproven.

`scoring.compute_scores` feeds `autopaper.py`, so switching this on `active`
would let an unvalidated research signal influence paper-trading decisions.
Don't, until the shadow comparison earns it.

## Safety properties

1. **Pull, not push.** Algotra decides when its inputs change. Tragent cannot
   reach in.
2. **Bounded.** `MAX_TILT_POINTS = 6.0` — at most 0.4 standard deviations on the
   100-centred scale, even at full conviction. Tragent decorates the score; it
   cannot dominate it.
3. **Fails open.** Tragent down, slow, or returning junk → scoring proceeds
   exactly as before. Verified by test.
4. **Honours Tragent's own gates.** Sectors Tragent flagged (thin evidence,
   single-driver, stale prices) get zero tilt rather than a downgraded one.
5. **Only the momentum scale is tilted.** `compute_scores` returns two scales:
   the 100-centred momentum score (15 pts = 1σ) and the 0-100 Final/hybrid
   score, where **50 is autopaper's hard exit threshold**. A ±6 tilt means very
   different things on those. The Final/hybrid scale is recorded but never
   tilted, so this signal cannot push a held paper position across its exit.
6. **Sector mapping is Tragent's.** Its curated ticker map (~57 large caps) is
   tried first. Every other stock — new listings included — falls back to the
   keyword `industry_rules` Tragent ships in the overlay, matched against the
   stock's Screener industry (then sector), which Algotra scrapes alongside
   fundamentals. Those rows carry `tragent_sector_source: "industry"` (coarser
   than the curated map). A stock with no industry yet still gets nothing.

## Freshness: `data_as_of`, not `cutoff_date`

Tragent's `data_freshness.cutoff_date` is its staleness **threshold** (today − 7
days), not the date of its data. Algotra used to read it as the data date, so
the overlay always looked 7 days old and the freshness gate zeroed every tilt —
the link was silently dead even while Tragent was current. Tragent now also
sends `data_as_of` (its newest bar) and Algotra gates on that, falling back to
`cutoff_date` only for older Tragent builds.

## Running it

```bash
# 1. Tragent (research)
cd ../Tragent && make serve            # :8100

# 2. Algotra (trading)
cd Algotra && make dev                 # :8000
```

Check the link:

```bash
curl -s localhost:8000/api/scanner/tragent | python3 -m json.tool
curl -X POST localhost:8000/api/scanner/tragent/refresh
```

The overlay is cached for 15 minutes; a stale-but-good overlay is preferred over
none, so a Tragent restart doesn't cause a regime change in Algotra.

## Going active — the bar to clear first

Before setting `TRAGENT_MODE=active`, you want evidence from **both**:

1. **Tragent's forward record.** `curl localhost:8100/api/scorecard` →
   `live_forward_record`. It reports `"sample_weight": "too few to interpret"`
   until 100+ graded predictions. Wait for `indicative` at minimum.
2. **The shadow comparison here.** Log `score_without_tragent` vs
   `score_with_tragent` over some weeks and check whether the tilt would have
   improved ranking, using Algotra's own cost-aware backtest — not eyeballing.

If neither shows an edge, the honest answer is to leave it in shadow
permanently. It costs nothing there and the sector annotations are still useful
context on the scanner.

## Turning it off entirely

```
TRAGENT_ENABLED=false
```

Every `tragent_*` field disappears and scoring is byte-identical to before the
integration existed.
