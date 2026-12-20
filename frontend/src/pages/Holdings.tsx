import { useEffect, useState } from 'react'
import { api } from '../api/client'
import { money, pct } from '../format'
import type { HoldingsData } from '../types'

export function Holdings() {
  const [data, setData] = useState<HoldingsData | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  async function load() {
    try {
      setData(await api<HoldingsData>('/holdings/portfolio'))
    } catch (e) {
      setMsg(String(e))
    }
  }
  useEffect(() => {
    load()
    const id = setInterval(load, 15000)
    return () => clearInterval(id)
  }, [])

  async function confirmAverage(symbol: string, level: number) {
    setBusy(`${symbol}-${level}`)
    setMsg(null)
    try {
      const r = await api<{ ok: boolean; mode?: string; error?: string }>('/holdings/average', {
        method: 'POST',
        body: JSON.stringify({ symbol, level }),
      })
      setMsg(r.ok ? `${r.mode === 'live' ? 'LIVE' : 'Paper'} averaging buy placed for ${symbol.replace('-EQ', '')} (−${level}% tranche).` : `Rejected: ${r.error}`)
      await load()
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="space-y-5">
      <div className="rounded-lg bg-rose-500/10 ring-1 ring-rose-500/30 px-4 py-3 text-xs text-rose-200/90 leading-relaxed">
        <b>⚠ Averaging down is a martingale — high risk.</b> Buying more as a stock falls compounds losses if it keeps
        dropping (a −80% stock needs +400% to break even). This tool only <b>recommends</b> the adds; every real buy needs
        your confirmation and the live safety gate. Nothing auto-fires.
      </div>

      {msg && (
        <div className="rounded-lg bg-slate-800/60 ring-1 ring-slate-700 px-4 py-2.5 text-sm text-slate-300">{msg}</div>
      )}

      {data && !data.connected && (
        <div className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-6 text-center text-sm text-slate-400">
          {data.message ?? 'Not connected.'} Go to the Universe tab and click Connect.
        </div>
      )}

      {data?.connected && (
        <>
          {/* Cash + shortfall banner */}
          {data.recommendations && data.recommendations.length > 0 && !data.sufficient_cash && (
            <div className="rounded-lg bg-amber-500/15 ring-1 ring-amber-500/40 px-4 py-3 text-sm text-amber-200">
              <b>Insufficient cash for the recommended averaging buys.</b> Need {money(data.total_cash_needed)}, have{' '}
              {money(data.cash ?? 0)} — <b>add {money(data.shortfall)}</b> to proceed. No orders will be placed until then.
            </div>
          )}

          <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
            <div className="flex items-center justify-between mb-4">
              <h2 className="font-semibold">Angel One holdings</h2>
              <div className="text-sm">
                <span className="text-slate-500">Available cash </span>
                <span className="font-semibold">{money(data.cash ?? 0)}</span>
                {data.recommendations && data.recommendations.length > 0 && (
                  <>
                    <span className="text-slate-600"> · </span>
                    <span className="text-slate-500">Needed </span>
                    <span className={data.sufficient_cash ? 'text-emerald-400' : 'text-amber-400'}>{money(data.total_cash_needed)}</span>
                  </>
                )}
              </div>
            </div>

            {data.holdings && data.holdings.length > 0 ? (
              <div className="overflow-hidden rounded-lg ring-1 ring-slate-800">
                <table className="w-full text-sm">
                  <thead className="bg-slate-800/60 text-slate-400 text-left">
                    <tr>
                      <th className="px-3 py-2 font-medium">Symbol</th>
                      <th className="px-3 py-2 font-medium text-right">Qty</th>
                      <th className="px-3 py-2 font-medium text-right">Avg</th>
                      <th className="px-3 py-2 font-medium text-right">LTP</th>
                      <th className="px-3 py-2 font-medium text-right">Invested</th>
                      <th className="px-3 py-2 font-medium text-right">Value</th>
                      <th className="px-3 py-2 font-medium text-right">P&L</th>
                      <th className="px-3 py-2 font-medium">Averaging</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.holdings.map((h) => (
                      <tr key={h.symbol} className="border-t border-slate-800">
                        <td className="px-3 py-2 font-mono text-slate-200">{h.symbol.replace('-EQ', '')}</td>
                        <td className="px-3 py-2 text-right">{h.qty}</td>
                        <td className="px-3 py-2 text-right text-slate-400">{h.avg_price}</td>
                        <td className="px-3 py-2 text-right">{h.ltp}</td>
                        <td className="px-3 py-2 text-right text-slate-400">{money(h.invested)}</td>
                        <td className="px-3 py-2 text-right">{money(h.current_value)}</td>
                        <td className={'px-3 py-2 text-right font-medium ' + (h.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400')}>
                          {money(h.pnl)} <span className="text-xs opacity-70">({pct(h.pnl_pct)})</span>
                        </td>
                        <td className="px-3 py-2">
                          {h.triggers.length === 0 ? (
                            <span className="text-xs text-slate-600">—</span>
                          ) : (
                            <div className="flex flex-wrap gap-1.5">
                              {h.triggers.map((t) => (
                                <button
                                  key={t.level}
                                  onClick={() => confirmAverage(h.symbol, t.level)}
                                  disabled={busy === `${h.symbol}-${t.level}` || !data.sufficient_cash}
                                  className="text-xs font-semibold px-2 py-1 rounded bg-rose-600 hover:bg-rose-500 disabled:opacity-40"
                                  title={`Add ${t.add_qty} @ ${t.price} = ${money(t.cash_needed)}`}
                                >
                                  −{t.level}% · buy {t.add_qty} ({money(t.cash_needed)})
                                </button>
                              ))}
                            </div>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="text-sm text-slate-500">{data.error ?? 'No holdings in your demat account.'}</p>
            )}
            <p className="mt-3 text-xs text-slate-600">
              Triggers: −50% → add 50% of invested · −80% → add 30%. Each fires once per down-leg; re-arms when the position
              returns to profit. Confirm places the buy through the safety gate (paper unless live is armed).
            </p>
          </section>
        </>
      )}
    </div>
  )
}
