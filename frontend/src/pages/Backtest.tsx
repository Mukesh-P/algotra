import { useEffect, useState } from 'react'
import type { ChangeEvent } from 'react'
import { api } from '../api/client'
import { EquityCurve } from '../components/EquityCurve'
import { fixed, money, num, pct } from '../format'
import type { BacktestResult, DataStatus, Preset } from '../types'

type Form = {
  preset: string
  direction: string
  side: string
  lookback: number
  thresholdPct: number
  holding_days: number
  capital: number
  max_positions: number
  slippageBps: number
  maxPrice: number
  useScreen: boolean
  minPromoter: number
  minFii: number
  minDii: number
  realisticSlip: boolean
}

const DEFAULT_FORM: Form = {
  preset: 'bounce_long',
  direction: 'down',
  side: 'long',
  lookback: 15,
  thresholdPct: 30,
  holding_days: 15,
  capital: 1_000_000,
  max_positions: 10,
  slippageBps: 10,
  maxPrice: 100,
  useScreen: false,
  minPromoter: 50,
  minFii: 10,
  minDii: 10,
  realisticSlip: true,
}

export function Backtest() {
  const [presets, setPresets] = useState<Preset[]>([])
  const [dataStatus, setDataStatus] = useState<DataStatus | null>(null)
  const [form, setForm] = useState<Form>(DEFAULT_FORM)
  const [buildLimit, setBuildLimit] = useState(100)
  const [building, setBuilding] = useState(false)
  const [running, setRunning] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [result, setResult] = useState<BacktestResult | null>(null)
  const [screenCount, setScreenCount] = useState<number>(0)

  async function loadStatus() {
    try {
      setDataStatus(await api<DataStatus>('/backtest/data/status'))
    } catch (e) {
      setMsg(String(e))
    }
  }
  useEffect(() => {
    api<{ presets: Preset[] }>('/backtest/presets').then((r) => setPresets(r.presets)).catch(() => {})
    api<{ loaded: number }>('/backtest/screen/status').then((r) => setScreenCount(r.loaded)).catch(() => {})
    loadStatus()
  }, [])

  function applyPreset(key: string) {
    const p = presets.find((x) => x.key === key)
    setForm((f) => ({ ...f, preset: key, direction: p?.direction ?? f.direction, side: p?.side ?? f.side }))
  }

  async function build() {
    setBuilding(true)
    setMsg(`Fetching ${buildLimit} symbols from Angel One (rate-limited ~3/s — this takes a while, and needs a live login)…`)
    try {
      const r = await api<{ fetched?: number; error?: string; error_count?: number }>(
        '/backtest/data/build',
        { method: 'POST', body: JSON.stringify({ limit: buildLimit, years: 3, exchange: 'NSE' }) },
      )
      if (r.error) setMsg(r.error)
      else setMsg(`Cache build done: fetched ${r.fetched} symbols (${r.error_count ?? 0} errors).`)
      await loadStatus()
    } catch (e) {
      setMsg(String(e))
    } finally {
      setBuilding(false)
    }
  }

  async function run() {
    setRunning(true)
    setMsg(null)
    setResult(null)
    try {
      const payload = {
        direction: form.direction,
        side: form.side,
        lookback: form.lookback,
        threshold: form.thresholdPct / 100,
        holding_days: form.holding_days,
        capital: form.capital,
        max_positions: form.max_positions,
        slippage_pct: form.slippageBps / 10000,
        slippage_mode: form.realisticSlip ? 'tiered' : 'flat',
        max_price: form.maxPrice > 0 ? form.maxPrice : null,
        use_screen: form.useScreen,
        min_promoter: form.minPromoter > 0 ? form.minPromoter : null,
        min_fii: form.minFii > 0 ? form.minFii : null,
        min_dii: form.minDii > 0 ? form.minDii : null,
      }
      const r = await api<BacktestResult>('/backtest/run', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      setResult(r)
      if (r.note) setMsg(r.note)
      if (r.error) setMsg(r.error)
    } catch (e) {
      setMsg(String(e))
    } finally {
      setRunning(false)
    }
  }

  const set = (k: keyof Form) => (e: ChangeEvent<HTMLInputElement>) =>
    setForm((f) => ({ ...f, [k]: Number(e.target.value) }))

  return (
    <div className="space-y-6">
      {msg && (
        <div className="rounded-lg bg-slate-800/60 ring-1 ring-slate-700 px-4 py-3 text-sm text-slate-300">
          {msg}
        </div>
      )}

      {/* Data cache */}
      <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
        <div className="flex items-center justify-between mb-3">
          <h2 className="font-semibold">Historical data cache</h2>
          <div className="flex items-center gap-2">
            <label className="text-xs text-slate-500">symbols</label>
            <input
              type="number"
              value={buildLimit}
              onChange={(e) => setBuildLimit(Number(e.target.value))}
              className="w-20 rounded-lg bg-slate-800 ring-1 ring-slate-700 px-2 py-1.5 text-sm outline-none focus:ring-indigo-500"
            />
            <button
              onClick={build}
              disabled={building}
              className="text-sm font-medium px-3 py-1.5 rounded-lg bg-slate-700 hover:bg-slate-600 disabled:opacity-50"
            >
              {building ? 'Building…' : 'Build cache (NSE)'}
            </button>
          </div>
        </div>
        <dl className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-sm">
          <Metric label="Symbols cached" value={dataStatus?.symbols} />
          <Metric label="Candles" value={dataStatus?.candles} />
          <div>
            <dt className="text-slate-500">From</dt>
            <dd className="font-medium">{dataStatus?.start ?? '—'}</dd>
          </div>
          <div>
            <dt className="text-slate-500">To</dt>
            <dd className="font-medium">{dataStatus?.end ?? '—'}</dd>
          </div>
        </dl>
        <p className="mt-3 text-xs text-slate-500">
          Needs a live Angel One login. For large builds use{' '}
          <span className="font-mono">scripts/build_cache.py</span>.
        </p>
      </section>

      {/* Strategy form */}
      <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
        <h2 className="font-semibold mb-4">Strategy</h2>
        <div className="mb-4">
          <label className="text-xs text-slate-500 block mb-1">Preset</label>
          <select
            value={form.preset}
            onChange={(e) => applyPreset(e.target.value)}
            className="w-full rounded-lg bg-slate-800 ring-1 ring-slate-700 px-3 py-2 text-sm outline-none focus:ring-indigo-500"
          >
            {presets.map((p) => (
              <option key={p.key} value={p.key}>
                {p.label}
              </option>
            ))}
          </select>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-3 gap-4">
          <Field label="Lookback (days)" value={form.lookback} onChange={set('lookback')} />
          <Field label="Threshold (%)" value={form.thresholdPct} onChange={set('thresholdPct')} />
          <Field label="Holding (days)" value={form.holding_days} onChange={set('holding_days')} />
          <Field label="Capital (₹)" value={form.capital} onChange={set('capital')} />
          <Field label="Max positions" value={form.max_positions} onChange={set('max_positions')} />
          <Field label="Slippage (bps/side)" value={form.slippageBps} onChange={set('slippageBps')} />
        </div>

        {/* Screen (fundamental + price filters) */}
        <div className="mt-4 rounded-lg bg-slate-800/40 ring-1 ring-slate-700/60 p-4">
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-sm font-semibold text-slate-300">Screen</h3>
            <span className="text-xs text-slate-500">
              {screenCount > 0 ? `${screenCount} stocks in imported screen` : 'no Screener.in import loaded'}
            </span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 items-end">
            <Field label="Max price (₹, 0=off)" value={form.maxPrice} onChange={set('maxPrice')} />
            <label className="flex items-center gap-2 text-sm text-slate-300 pb-2">
              <input
                type="checkbox"
                checked={form.useScreen}
                onChange={(e) => setForm((f) => ({ ...f, useScreen: e.target.checked }))}
                className="accent-indigo-500"
              />
              Only screened stocks
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-300 pb-2">
              <input
                type="checkbox"
                checked={form.realisticSlip}
                onChange={(e) => setForm((f) => ({ ...f, realisticSlip: e.target.checked }))}
                className="accent-indigo-500"
              />
              Realistic slippage (cheap stocks)
            </label>
            {form.useScreen && (
              <>
                <Field label="Min promoter %" value={form.minPromoter} onChange={set('minPromoter')} />
                <Field
                  label="Min FII or DII %"
                  value={form.minFii}
                  onChange={(e) => {
                    const v = Number(e.target.value)
                    setForm((f) => ({ ...f, minFii: v, minDii: v }))
                  }}
                />
              </>
            )}
          </div>
          {form.useScreen && screenCount === 0 && (
            <p className="mt-2 text-xs text-amber-400">
              No screened universe imported — the screen won't apply. Import a Screener.in export with{' '}
              <span className="font-mono">scripts/import_screener.py</span>.
            </p>
          )}
        </div>

        <div className="mt-5 flex items-center gap-3">
          <button
            onClick={run}
            disabled={running}
            className="text-sm font-semibold px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50"
          >
            {running ? 'Running…' : 'Run backtest'}
          </button>
          <span className="text-xs text-slate-500">
            {form.side === 'short' ? 'Short side is research-only (not executable in delivery).' : 'Long side — tradable in delivery.'}
          </span>
        </div>
      </section>

      {result?.summary && (
        <Results result={result} />
      )}
    </div>
  )
}

function Results({ result }: { result: BacktestResult }) {
  const s = result.summary!
  const p = result.portfolio!
  const v = result.verdict!
  return (
    <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5 space-y-5">
      <div
        className={
          'rounded-lg px-4 py-3 text-sm font-medium ring-1 ' +
          (v.survives_costs
            ? 'bg-emerald-500/10 text-emerald-300 ring-emerald-500/30'
            : 'bg-rose-500/10 text-rose-300 ring-rose-500/30')
        }
      >
        {v.note} {!v.executable && '(research-only side)'}
      </div>

      <div>
        <h3 className="text-sm font-semibold text-slate-400 mb-2">Per-trade (gross → net of costs)</h3>
        <dl className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-sm">
          <Metric label="Trades" value={s.n_trades} />
          <M label="Win rate" v={pct(s.win_rate)} />
          <M label="Avg gross" v={pct(s.avg_gross_ret, 2)} />
          <M label="Avg net" v={pct(s.avg_net_ret, 2)} tone={s.avg_net_ret >= 0 ? 'up' : 'down'} />
          <M label="Profit factor" v={fixed(s.profit_factor)} />
          <M label="Avg cost" v={`${Math.round(s.avg_cost_bps)} bps`} />
          <M label="Total costs" v={money(s.total_costs)} />
          <M label="Net P&L" v={money(s.net_total_pnl)} tone={s.net_total_pnl >= 0 ? 'up' : 'down'} />
        </dl>
      </div>

      <div>
        <h3 className="text-sm font-semibold text-slate-400 mb-2">
          Portfolio ({p.start_date} → {p.end_date})
        </h3>
        <dl className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-sm mb-3">
          <M label="Total return" v={pct(p.total_return)} tone={p.total_return >= 0 ? 'up' : 'down'} />
          <M label="CAGR" v={pct(p.cagr)} tone={p.cagr >= 0 ? 'up' : 'down'} />
          <M label="Max drawdown" v={pct(p.max_drawdown)} tone="down" />
          <M label="Sharpe" v={fixed(p.sharpe)} />
        </dl>
        <EquityCurve points={result.equity_curve ?? []} baseline={p.start_equity} />
      </div>

      {result.trades_sample && result.trades_sample.length > 0 && (
        <div>
          <h3 className="text-sm font-semibold text-slate-400 mb-2">Recent trades</h3>
          <div className="overflow-hidden rounded-lg ring-1 ring-slate-800">
            <table className="w-full text-sm">
              <thead className="bg-slate-800/60 text-slate-400 text-left">
                <tr>
                  <th className="px-3 py-2 font-medium">Symbol</th>
                  <th className="px-3 py-2 font-medium">Entry</th>
                  <th className="px-3 py-2 font-medium">Exit</th>
                  <th className="px-3 py-2 font-medium text-right">Net ret</th>
                  <th className="px-3 py-2 font-medium text-right">Net P&L</th>
                </tr>
              </thead>
              <tbody>
                {result.trades_sample.map((t, i) => (
                  <tr key={i} className="border-t border-slate-800">
                    <td className="px-3 py-2 font-mono">{t.symbol}</td>
                    <td className="px-3 py-2 text-slate-400">{t.entry_date}</td>
                    <td className="px-3 py-2 text-slate-400">{t.exit_date}</td>
                    <td className={'px-3 py-2 text-right ' + (t.ret_net >= 0 ? 'text-emerald-400' : 'text-rose-400')}>
                      {pct(t.ret_net, 2)}
                    </td>
                    <td className={'px-3 py-2 text-right ' + (t.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400')}>
                      {money(t.net_pnl)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  )
}

function Field({
  label,
  value,
  onChange,
}: {
  label: string
  value: number
  onChange: (e: ChangeEvent<HTMLInputElement>) => void
}) {
  return (
    <div>
      <label className="text-xs text-slate-500 block mb-1">{label}</label>
      <input
        type="number"
        value={value}
        onChange={onChange}
        className="w-full rounded-lg bg-slate-800 ring-1 ring-slate-700 px-3 py-2 text-sm outline-none focus:ring-indigo-500"
      />
    </div>
  )
}

function Metric({ label, value }: { label: string; value?: number }) {
  return (
    <div>
      <dt className="text-slate-500">{label}</dt>
      <dd className="text-2xl font-semibold tabular-nums">{value != null ? num(value) : '—'}</dd>
    </div>
  )
}

function M({ label, v, tone }: { label: string; v: string; tone?: 'up' | 'down' }) {
  const color = tone === 'up' ? 'text-emerald-400' : tone === 'down' ? 'text-rose-400' : 'text-slate-100'
  return (
    <div>
      <dt className="text-slate-500">{label}</dt>
      <dd className={`text-lg font-semibold tabular-nums ${color}`}>{v}</dd>
    </div>
  )
}
