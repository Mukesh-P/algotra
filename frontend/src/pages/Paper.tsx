import { useEffect, useState } from 'react'
import type { ChangeEvent, ReactNode } from 'react'
import { api } from '../api/client'
import { EquityCurve } from '../components/EquityCurve'
import { money, num, pct } from '../format'
import type { PaperState } from '../types'

type Cfg = {
  capital: number
  lookback: number
  thresholdPct: number
  holding_days: number
  max_positions: number
  slippageBps: number
}

const DEFAULT_CFG: Cfg = {
  capital: 1_000_000,
  lookback: 15,
  thresholdPct: 30,
  holding_days: 15,
  max_positions: 10,
  slippageBps: 10,
}

export function Paper() {
  const [state, setState] = useState<PaperState | null>(null)
  const [cfg, setCfg] = useState<Cfg>(DEFAULT_CFG)
  const [busy, setBusy] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  async function load() {
    try {
      setState(await api<PaperState>('/paper/state'))
    } catch (e) {
      setMsg(String(e))
    }
  }
  useEffect(() => {
    load()
  }, [])

  async function reset() {
    setBusy('reset')
    setMsg(null)
    try {
      const r = await api<PaperState>('/paper/reset', {
        method: 'POST',
        body: JSON.stringify({
          capital: cfg.capital,
          lookback: cfg.lookback,
          threshold: cfg.thresholdPct / 100,
          holding_days: cfg.holding_days,
          max_positions: cfg.max_positions,
          slippage_pct: cfg.slippageBps / 10000,
        }),
      })
      setState(r)
      setMsg('Paper account reset. Step forward to run the simulation.')
    } catch (e) {
      setMsg(String(e))
    } finally {
      setBusy(null)
    }
  }

  async function step(body: { days?: number; to_end?: boolean }, key: string) {
    setBusy(key)
    setMsg(null)
    try {
      const r = await api<{ state: PaperState; steps: number; events: { date: string; filled: number; exited: number; signaled: number }[]; error?: string }>(
        '/paper/step',
        { method: 'POST', body: JSON.stringify(body) },
      )
      if (r.error) {
        setMsg(r.error)
        return
      }
      setState(r.state)
      const e = r.events?.[r.events.length - 1]
      if (e) setMsg(`Advanced ${r.steps} day(s) → ${e.date}: ${e.filled} filled, ${e.exited} exited, ${e.signaled} new signals.`)
    } catch (e) {
      setMsg(String(e))
    } finally {
      setBusy(null)
    }
  }

  const set = (k: keyof Cfg) => (e: ChangeEvent<HTMLInputElement>) =>
    setCfg((c) => ({ ...c, [k]: Number(e.target.value) }))

  const started = state?.initialized && state.as_of_date

  return (
    <div className="space-y-6">
      <div className="rounded-lg bg-emerald-500/10 ring-1 ring-emerald-500/30 px-4 py-2.5 text-sm text-emerald-300">
        Simulated only — no real orders are placed. Mirrors the Phase 2 backtest (next-day-open entry, equal-weight, time-based exit).
      </div>
      {msg && (
        <div className="rounded-lg bg-slate-800/60 ring-1 ring-slate-700 px-4 py-3 text-sm text-slate-300">
          {msg}
        </div>
      )}

      {/* Setup + controls */}
      <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
        <div className="flex items-center justify-between mb-4">
          <h2 className="font-semibold">Simulation</h2>
          <div className="flex items-center gap-2">
            <button onClick={() => step({ days: 1 }, 's1')} disabled={!!busy || !started}
              className="text-sm font-medium px-3 py-1.5 rounded-lg bg-slate-700 hover:bg-slate-600 disabled:opacity-40">
              {busy === 's1' ? '…' : 'Step +1'}
            </button>
            <button onClick={() => step({ days: 20 }, 's20')} disabled={!!busy || !started}
              className="text-sm font-medium px-3 py-1.5 rounded-lg bg-slate-700 hover:bg-slate-600 disabled:opacity-40">
              {busy === 's20' ? '…' : 'Step +20'}
            </button>
            <button onClick={() => step({ to_end: true }, 'end')} disabled={!!busy || !started}
              className="text-sm font-medium px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40">
              {busy === 'end' ? 'Running…' : 'Run to end'}
            </button>
          </div>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-6 gap-3">
          <Field label="Capital (₹)" value={cfg.capital} onChange={set('capital')} />
          <Field label="Lookback" value={cfg.lookback} onChange={set('lookback')} />
          <Field label="Threshold %" value={cfg.thresholdPct} onChange={set('thresholdPct')} />
          <Field label="Holding" value={cfg.holding_days} onChange={set('holding_days')} />
          <Field label="Max pos" value={cfg.max_positions} onChange={set('max_positions')} />
          <Field label="Slip bps" value={cfg.slippageBps} onChange={set('slippageBps')} />
        </div>
        <div className="mt-4 flex items-center gap-3">
          <button onClick={reset} disabled={!!busy}
            className="text-sm font-semibold px-4 py-2 rounded-lg bg-rose-600/90 hover:bg-rose-600 disabled:opacity-50">
            {busy === 'reset' ? 'Resetting…' : started ? 'Reset & reconfigure' : 'Initialize paper account'}
          </button>
          <span className="text-xs text-slate-500">
            {started ? `Simulation date: ${state?.as_of_date}` : 'Not started — initialize, then step forward. (Requires a built data cache.)'}
          </span>
        </div>
      </section>

      {started && state && (
        <>
          <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
            <dl className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-sm">
              <M label="Equity" v={money(state.equity)} />
              <M label="Total return" v={pct(state.total_return)} tone={(state.total_return ?? 0) >= 0 ? 'up' : 'down'} />
              <M label="Cash" v={money(state.cash)} />
              <M label="Holdings" v={money(state.holdings_value)} />
              <M label="Realized P&L" v={money(state.realized_pnl)} tone={(state.realized_pnl ?? 0) >= 0 ? 'up' : 'down'} />
              <M label="Unrealized" v={money(state.unrealized_pnl)} tone={(state.unrealized_pnl ?? 0) >= 0 ? 'up' : 'down'} />
              <M label="Trades" v={num(state.n_trades)} />
              <M label="Win rate" v={pct(state.win_rate)} />
            </dl>
            {state.equity_curve && state.equity_curve.length > 1 && (
              <div className="mt-4">
                <EquityCurve points={state.equity_curve} baseline={state.starting_capital} />
              </div>
            )}
          </section>

          <div className="grid md:grid-cols-2 gap-6">
            <Panel title={`Open positions (${state.n_open ?? 0})`}>
              {state.positions && state.positions.length > 0 ? (
                <table className="w-full text-sm">
                  <thead className="bg-slate-800/60 text-slate-400 text-left">
                    <tr>
                      <th className="px-3 py-2 font-medium">Symbol</th>
                      <th className="px-3 py-2 font-medium text-right">Qty</th>
                      <th className="px-3 py-2 font-medium text-right">Entry</th>
                      <th className="px-3 py-2 font-medium">Exit by</th>
                      <th className="px-3 py-2 font-medium text-right">uP&L</th>
                    </tr>
                  </thead>
                  <tbody>
                    {state.positions.map((p) => (
                      <tr key={p.symbol} className="border-t border-slate-800">
                        <td className="px-3 py-2 font-mono">{p.symbol}</td>
                        <td className="px-3 py-2 text-right">{p.qty}</td>
                        <td className="px-3 py-2 text-right text-slate-400">{p.entry_price}</td>
                        <td className="px-3 py-2 text-slate-400">{p.planned_exit_date}</td>
                        <td className={'px-3 py-2 text-right ' + (p.unrealized_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400')}>
                          {money(p.unrealized_pnl)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <Empty text={`No open positions${state.n_pending ? ` (${state.n_pending} pending fills next step)` : ''}.`} />
              )}
            </Panel>

            <Panel title={`Recent trades (${state.n_trades ?? 0} total)`}>
              {state.trades && state.trades.length > 0 ? (
                <table className="w-full text-sm">
                  <thead className="bg-slate-800/60 text-slate-400 text-left">
                    <tr>
                      <th className="px-3 py-2 font-medium">Symbol</th>
                      <th className="px-3 py-2 font-medium">Exit</th>
                      <th className="px-3 py-2 font-medium text-right">Net ret</th>
                      <th className="px-3 py-2 font-medium text-right">Net P&L</th>
                    </tr>
                  </thead>
                  <tbody>
                    {state.trades.slice().reverse().map((t, i) => (
                      <tr key={i} className="border-t border-slate-800">
                        <td className="px-3 py-2 font-mono">{t.symbol}</td>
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
              ) : (
                <Empty text="No closed trades yet." />
              )}
            </Panel>
          </div>
        </>
      )}
    </div>
  )
}

function Field({ label, value, onChange }: { label: string; value: number; onChange: (e: ChangeEvent<HTMLInputElement>) => void }) {
  return (
    <div>
      <label className="text-xs text-slate-500 block mb-1">{label}</label>
      <input type="number" value={value} onChange={onChange}
        className="w-full rounded-lg bg-slate-800 ring-1 ring-slate-700 px-3 py-2 text-sm outline-none focus:ring-indigo-500" />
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

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
      <h3 className="font-semibold mb-3">{title}</h3>
      <div className="overflow-hidden rounded-lg ring-1 ring-slate-800">{children}</div>
    </section>
  )
}

function Empty({ text }: { text: string }) {
  return <div className="px-3 py-6 text-sm text-slate-500 text-center">{text}</div>
}
