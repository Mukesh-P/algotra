import { useEffect, useState } from 'react'
import { api } from '../api/client'
import { EquityCurve } from '../components/EquityCurve'
import { money, num, pct } from '../format'
import type { OverviewData } from '../types'

export function Overview({ go }: { go: (tab: string) => void }) {
  const [data, setData] = useState<OverviewData | null>(null)
  const [err, setErr] = useState<string | null>(null)

  async function load() {
    try {
      setData(await api<OverviewData>('/overview'))
      setErr(null)
    } catch (e) {
      setErr(String(e))
    }
  }
  useEffect(() => {
    load()
    const id = setInterval(load, 5000) // live refresh
    return () => clearInterval(id)
  }, [])

  if (err) return <div className="text-sm text-rose-400">{err}</div>
  if (!data) return <div className="text-sm text-slate-500">Loading…</div>

  const p = data.paper
  const liveMode = !data.live.paper_trading && data.live.armed

  return (
    <div className="space-y-6">
      {/* Status strip */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
        <Card
          title="Broker"
          value={data.broker.connected ? (data.broker.profile_name ?? 'Connected') : 'Not connected'}
          tone={data.broker.connected ? 'up' : 'muted'}
          onClick={() => go('universe')}
        />
        <Card
          title="Mode"
          value={data.live.paper_trading ? 'PAPER' : liveMode ? 'LIVE · ARMED' : 'LIVE · disarmed'}
          tone={data.live.paper_trading ? 'up' : liveMode ? 'down' : 'warn'}
          onClick={() => go('live')}
        />
        <Card title="Universe" value={`${num(data.universe.universe)} names`} sub={`${num(data.universe.nse)} NSE · ${num(data.universe.bse)} BSE`} onClick={() => go('universe')} />
        <Card
          title="Data cache"
          value={`${num(data.data.symbols)} symbols`}
          sub={data.data.start ? `${data.data.start} → ${data.data.end}` : 'empty — build in Backtest'}
          onClick={() => go('backtest')}
        />
      </div>

      {/* Paper P&L */}
      <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
        <div className="flex items-center justify-between mb-4">
          <h2 className="font-semibold">Paper portfolio</h2>
          <button onClick={() => go('paper')} className="text-xs font-medium px-2.5 py-1 rounded-lg bg-slate-700 hover:bg-slate-600">
            Open paper →
          </button>
        </div>
        {p ? (
          <>
            <dl className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-sm mb-4">
              <M label="Equity" v={money(p.equity)} />
              <M label="Total return" v={pct(p.total_return)} tone={p.total_return >= 0 ? 'up' : 'down'} />
              <M label="Realized P&L" v={money(p.realized_pnl)} tone={p.realized_pnl >= 0 ? 'up' : 'down'} />
              <M label="Unrealized" v={money(p.unrealized_pnl)} tone={p.unrealized_pnl >= 0 ? 'up' : 'down'} />
              <M label="Open positions" v={num(p.n_open)} />
              <M label="Pending" v={num(p.n_pending)} />
              <M label="Trades" v={num(p.n_trades)} />
              <M label="Win rate" v={pct(p.win_rate)} />
            </dl>
            {p.equity_curve.length > 1 ? (
              <EquityCurve points={p.equity_curve} baseline={p.starting_capital} />
            ) : (
              <p className="text-sm text-slate-500">Step the paper simulation to build an equity curve.</p>
            )}
            <p className="mt-2 text-xs text-slate-600">As of {p.as_of_date ?? '—'} · dashed line = starting capital (break-even).</p>
          </>
        ) : (
          <p className="text-sm text-slate-500">
            Paper account not initialized.{' '}
            <button onClick={() => go('paper')} className="text-indigo-400 hover:underline">Start paper trading →</button>
          </p>
        )}
      </section>

      {/* Recent orders */}
      <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
        <div className="flex items-center justify-between mb-3">
          <h2 className="font-semibold">Recent orders</h2>
          <button onClick={() => go('live')} className="text-xs font-medium px-2.5 py-1 rounded-lg bg-slate-700 hover:bg-slate-600">
            Open live →
          </button>
        </div>
        {data.orders.length > 0 ? (
          <div className="overflow-hidden rounded-lg ring-1 ring-slate-800">
            <table className="w-full text-sm">
              <thead className="bg-slate-800/60 text-slate-400 text-left">
                <tr>
                  <th className="px-3 py-2 font-medium">Mode</th>
                  <th className="px-3 py-2 font-medium">Symbol</th>
                  <th className="px-3 py-2 font-medium">Side</th>
                  <th className="px-3 py-2 font-medium text-right">Qty</th>
                  <th className="px-3 py-2 font-medium">Status</th>
                </tr>
              </thead>
              <tbody>
                {data.orders.map((o) => (
                  <tr key={o.id} className="border-t border-slate-800">
                    <td className="px-3 py-2">
                      <span className={'text-xs font-semibold px-1.5 py-0.5 rounded ' + (o.mode === 'live' ? 'bg-rose-500/20 text-rose-300' : 'bg-slate-700 text-slate-300')}>{o.mode}</span>
                    </td>
                    <td className="px-3 py-2 font-mono">{o.symbol}</td>
                    <td className="px-3 py-2">{o.side}</td>
                    <td className="px-3 py-2 text-right">{o.qty}</td>
                    <td className={'px-3 py-2 ' + (o.status === 'REJECTED' ? 'text-rose-400' : o.status === 'PLACED' ? 'text-emerald-400' : 'text-slate-300')}>{o.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-sm text-slate-500">No orders yet.</p>
        )}
      </section>
    </div>
  )
}

function Card({ title, value, sub, tone, onClick }: { title: string; value: string; sub?: string; tone?: 'up' | 'down' | 'warn' | 'muted'; onClick?: () => void }) {
  const color =
    tone === 'up' ? 'text-emerald-400' : tone === 'down' ? 'text-rose-400' : tone === 'warn' ? 'text-amber-400' : 'text-slate-100'
  return (
    <button onClick={onClick} className="text-left rounded-xl bg-slate-900 ring-1 ring-slate-800 hover:ring-slate-700 p-4">
      <div className="text-xs text-slate-500">{title}</div>
      <div className={`text-lg font-semibold ${color}`}>{value}</div>
      {sub && <div className="text-xs text-slate-500 mt-0.5">{sub}</div>}
    </button>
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
