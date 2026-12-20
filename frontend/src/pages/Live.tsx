import { useEffect, useState } from 'react'
import { api } from '../api/client'
import { money, pct } from '../format'
import type { LiveStatus, OrderLogEntry, OrderSuggestion } from '../types'

type Ticket = {
  symbol: string
  exchange: string
  side: 'BUY' | 'SELL'
  qty: number
  order_type: 'MARKET' | 'LIMIT'
  price: number
}

const EMPTY_TICKET: Ticket = {
  symbol: '',
  exchange: 'NSE',
  side: 'BUY',
  qty: 0,
  order_type: 'MARKET',
  price: 0,
}

export function Live() {
  const [status, setStatus] = useState<LiveStatus | null>(null)
  const [phrase, setPhrase] = useState('')
  const [signals, setSignals] = useState<OrderSuggestion[]>([])
  const [orders, setOrders] = useState<OrderLogEntry[]>([])
  const [ticket, setTicket] = useState<Ticket>(EMPTY_TICKET)
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  async function loadStatus() {
    try {
      setStatus(await api<LiveStatus>('/live/status'))
    } catch (e) {
      setMsg(String(e))
    }
  }
  async function loadOrders() {
    try {
      setOrders(await api<OrderLogEntry[]>('/live/orders'))
    } catch {
      /* ignore */
    }
  }
  useEffect(() => {
    loadStatus()
    loadOrders()
  }, [])

  async function arm() {
    setBusy('arm')
    setMsg(null)
    try {
      const r = await api<LiveStatus & { armed: boolean; error?: string }>('/live/arm', {
        method: 'POST',
        body: JSON.stringify({ confirm: phrase }),
      })
      setPhrase('')
      if (r.error) setMsg(r.error)
      await loadStatus()
    } catch (e) {
      setMsg(String(e))
    } finally {
      setBusy(null)
    }
  }

  async function disarm() {
    setBusy('disarm')
    try {
      await api('/live/disarm', { method: 'POST' })
      await loadStatus()
      setMsg('Live trading disarmed. Back to simulated-only.')
    } finally {
      setBusy(null)
    }
  }

  async function scan() {
    setBusy('scan')
    setMsg(null)
    try {
      const r = await api<{ signals: OrderSuggestion[]; count: number }>('/live/signals')
      setSignals(r.signals)
      setMsg(`${r.count} signal(s) as of latest cached data.`)
    } catch (e) {
      setMsg(String(e))
    } finally {
      setBusy(null)
    }
  }

  function prepare(s: OrderSuggestion) {
    setTicket({ symbol: s.symbol, exchange: s.exchange, side: 'BUY', qty: s.suggested_qty, order_type: 'MARKET', price: 0 })
    setConfirming(false)
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  async function placeConfirmed() {
    setBusy('place')
    try {
      const r = await api<{ ok: boolean; mode?: string; error?: string; order?: OrderLogEntry }>('/live/order', {
        method: 'POST',
        body: JSON.stringify({ ...ticket, confirm: true }),
      })
      setConfirming(false)
      if (r.ok) setMsg(`${r.mode === 'live' ? 'LIVE' : 'Paper'} order ${r.order?.status} for ${ticket.side} ${ticket.qty} ${ticket.symbol}.`)
      else setMsg(`Rejected: ${r.error}`)
      await Promise.all([loadOrders(), loadStatus()])
    } catch (e) {
      setMsg(String(e))
    } finally {
      setBusy(null)
    }
  }

  const isLive = !!status && status.live_ready
  const modeLabel = isLive ? 'LIVE' : 'PAPER'

  return (
    <div className="space-y-6">
      <Banner status={status} onDisarm={disarm} busy={busy === 'disarm'} />
      {msg && (
        <div className="rounded-lg bg-slate-800/60 ring-1 ring-slate-700 px-4 py-3 text-sm text-slate-300">{msg}</div>
      )}

      {/* Arm control */}
      {status && !status.paper_trading && (
        <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
          <h2 className="font-semibold mb-3">Arm live trading (step 1)</h2>
          {status.armed ? (
            <p className="text-sm text-slate-400">
              Armed — {status.armed_seconds_left}s remaining. Use the kill switch above to disarm.
            </p>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <input
                value={phrase}
                onChange={(e) => setPhrase(e.target.value)}
                placeholder="Type: ENABLE LIVE TRADING"
                className="flex-1 min-w-[240px] rounded-lg bg-slate-800 ring-1 ring-slate-700 px-3 py-2 text-sm outline-none focus:ring-rose-500"
              />
              <button
                onClick={arm}
                disabled={busy === 'arm' || !status.can_arm || phrase !== 'ENABLE LIVE TRADING'}
                className="text-sm font-semibold px-4 py-2 rounded-lg bg-rose-600 hover:bg-rose-500 disabled:opacity-40"
              >
                {busy === 'arm' ? 'Arming…' : 'Arm'}
              </button>
              {!status.can_arm && (
                <span className="text-xs text-amber-400">Connect to Angel One first.</span>
              )}
            </div>
          )}
        </section>
      )}

      {/* Order ticket */}
      <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
        <h2 className="font-semibold mb-4">Order ticket (step 2: confirm each order)</h2>
        <div className="grid grid-cols-2 sm:grid-cols-6 gap-3">
          <Text label="Symbol" value={ticket.symbol} onChange={(v) => setTicket({ ...ticket, symbol: v.toUpperCase() })} />
          <Select label="Exchange" value={ticket.exchange} options={['NSE', 'BSE']} onChange={(v) => setTicket({ ...ticket, exchange: v })} />
          <Select label="Side" value={ticket.side} options={['BUY', 'SELL']} onChange={(v) => setTicket({ ...ticket, side: v as Ticket['side'] })} />
          <NumberF label="Qty" value={ticket.qty} onChange={(v) => setTicket({ ...ticket, qty: v })} />
          <Select label="Type" value={ticket.order_type} options={['MARKET', 'LIMIT']} onChange={(v) => setTicket({ ...ticket, order_type: v as Ticket['order_type'] })} />
          <NumberF label="Price" value={ticket.price} onChange={(v) => setTicket({ ...ticket, price: v })} disabled={ticket.order_type === 'MARKET'} />
        </div>

        {!confirming ? (
          <button
            onClick={() => setConfirming(true)}
            disabled={!ticket.symbol || ticket.qty <= 0}
            className="mt-4 text-sm font-semibold px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40"
          >
            Review order
          </button>
        ) : (
          <div className={'mt-4 rounded-lg p-4 ring-1 ' + (isLive ? 'bg-rose-500/10 ring-rose-500/40' : 'bg-slate-800/60 ring-slate-700')}>
            <p className="text-sm mb-3">
              Confirm{' '}
              <span className={isLive ? 'text-rose-300 font-bold' : 'text-slate-200 font-semibold'}>
                {modeLabel} {ticket.side} {ticket.qty} {ticket.symbol} ({ticket.exchange}) {ticket.order_type}
                {ticket.order_type === 'LIMIT' ? ` @ ${ticket.price}` : ''}
              </span>
              {isLive ? ' — this sends a REAL order to Angel One.' : ' — simulated only.'}
            </p>
            <div className="flex gap-2">
              <button
                onClick={placeConfirmed}
                disabled={busy === 'place'}
                className={'text-sm font-semibold px-4 py-2 rounded-lg disabled:opacity-40 ' + (isLive ? 'bg-rose-600 hover:bg-rose-500' : 'bg-emerald-600 hover:bg-emerald-500')}
              >
                {busy === 'place' ? 'Placing…' : `Confirm & place ${modeLabel} order`}
              </button>
              <button onClick={() => setConfirming(false)} className="text-sm px-4 py-2 rounded-lg bg-slate-700 hover:bg-slate-600">
                Cancel
              </button>
            </div>
          </div>
        )}
      </section>

      {/* Live signals */}
      <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
        <div className="flex items-center justify-between mb-3">
          <h2 className="font-semibold">Today's signals (suggestions)</h2>
          <button onClick={scan} disabled={busy === 'scan'} className="text-sm font-medium px-3 py-1.5 rounded-lg bg-slate-700 hover:bg-slate-600 disabled:opacity-50">
            {busy === 'scan' ? 'Scanning…' : 'Scan'}
          </button>
        </div>
        {signals.length > 0 ? (
          <div className="overflow-hidden rounded-lg ring-1 ring-slate-800">
            <table className="w-full text-sm">
              <thead className="bg-slate-800/60 text-slate-400 text-left">
                <tr>
                  <th className="px-3 py-2 font-medium">Symbol</th>
                  <th className="px-3 py-2 font-medium">Exch</th>
                  <th className="px-3 py-2 font-medium text-right">Last</th>
                  <th className="px-3 py-2 font-medium text-right">15d ret</th>
                  <th className="px-3 py-2 font-medium text-right">Sugg. qty</th>
                  <th className="px-3 py-2 font-medium"></th>
                </tr>
              </thead>
              <tbody>
                {signals.map((s) => (
                  <tr key={`${s.exchange}-${s.symbol}`} className="border-t border-slate-800">
                    <td className="px-3 py-2 font-mono">{s.symbol}</td>
                    <td className="px-3 py-2">{s.exchange}</td>
                    <td className="px-3 py-2 text-right text-slate-400">{s.last_close}</td>
                    <td className="px-3 py-2 text-right text-emerald-400">{pct(s.trailing_return)}</td>
                    <td className="px-3 py-2 text-right">{s.suggested_qty}</td>
                    <td className="px-3 py-2 text-right">
                      <button onClick={() => prepare(s)} className="text-xs font-medium px-2 py-1 rounded bg-indigo-600/80 hover:bg-indigo-500">
                        Prepare
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-sm text-slate-500">No signals loaded. Build a data cache (Backtest tab) and click Scan.</p>
        )}
      </section>

      {/* Order log */}
      <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
        <h2 className="font-semibold mb-3">Order log</h2>
        {orders.length > 0 ? (
          <div className="overflow-hidden rounded-lg ring-1 ring-slate-800">
            <table className="w-full text-sm">
              <thead className="bg-slate-800/60 text-slate-400 text-left">
                <tr>
                  <th className="px-3 py-2 font-medium">Mode</th>
                  <th className="px-3 py-2 font-medium">Symbol</th>
                  <th className="px-3 py-2 font-medium">Side</th>
                  <th className="px-3 py-2 font-medium text-right">Qty</th>
                  <th className="px-3 py-2 font-medium">Status</th>
                  <th className="px-3 py-2 font-medium">Note</th>
                </tr>
              </thead>
              <tbody>
                {orders.map((o) => (
                  <tr key={o.id} className="border-t border-slate-800">
                    <td className="px-3 py-2">
                      <span className={'text-xs font-semibold px-1.5 py-0.5 rounded ' + (o.mode === 'live' ? 'bg-rose-500/20 text-rose-300' : 'bg-slate-700 text-slate-300')}>
                        {o.mode}
                      </span>
                    </td>
                    <td className="px-3 py-2 font-mono">{o.symbol}</td>
                    <td className="px-3 py-2">{o.side}</td>
                    <td className="px-3 py-2 text-right">{o.qty}</td>
                    <td className={'px-3 py-2 ' + (o.status === 'REJECTED' ? 'text-rose-400' : o.status === 'PLACED' ? 'text-emerald-400' : 'text-slate-300')}>
                      {o.status}
                    </td>
                    <td className="px-3 py-2 text-slate-500 text-xs">{o.message}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-sm text-slate-500">No orders yet.</p>
        )}
      </section>

      {status && (
        <p className="text-xs text-slate-600">
          Guardrails: max {money(status.guardrails.max_order_value)}/order · {status.guardrails.max_orders_per_day} orders/day · {status.guardrails.allowed_exchanges.join('/')} only.
        </p>
      )}
    </div>
  )
}

function Banner({ status, onDisarm, busy }: { status: LiveStatus | null; onDisarm: () => void; busy: boolean }) {
  if (!status) return null
  if (status.paper_trading) {
    return (
      <div className="rounded-lg bg-emerald-500/10 ring-1 ring-emerald-500/30 px-4 py-3 text-sm text-emerald-300">
        <b>PAPER mode.</b> Live trading is disabled (PAPER_TRADING=true). To enable it, set PAPER_TRADING=false in .env and restart — orders here still simulate until you do.
      </div>
    )
  }
  if (status.armed) {
    return (
      <div className="rounded-lg bg-rose-500/15 ring-1 ring-rose-500/40 px-4 py-3 flex items-center justify-between">
        <span className="text-sm text-rose-200">
          <b>● LIVE ARMED</b> — real orders will be sent to Angel One ({status.armed_seconds_left}s left).
        </span>
        <button onClick={onDisarm} disabled={busy} className="text-sm font-semibold px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 disabled:opacity-50">
          {busy ? '…' : 'DISARM (kill switch)'}
        </button>
      </div>
    )
  }
  return (
    <div className="rounded-lg bg-amber-500/10 ring-1 ring-amber-500/30 px-4 py-3 text-sm text-amber-300">
      <b>LIVE available — disarmed.</b> Orders simulate until you arm below. {status.connected ? '' : 'Not connected to Angel One.'}
    </div>
  )
}

function Text({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) {
  return (
    <div>
      <label className="text-xs text-slate-500 block mb-1">{label}</label>
      <input value={value} onChange={(e) => onChange(e.target.value)}
        className="w-full rounded-lg bg-slate-800 ring-1 ring-slate-700 px-3 py-2 text-sm outline-none focus:ring-indigo-500" />
    </div>
  )
}

function NumberF({ label, value, onChange, disabled }: { label: string; value: number; onChange: (v: number) => void; disabled?: boolean }) {
  return (
    <div>
      <label className="text-xs text-slate-500 block mb-1">{label}</label>
      <input type="number" value={value} disabled={disabled} onChange={(e) => onChange(Number(e.target.value))}
        className="w-full rounded-lg bg-slate-800 ring-1 ring-slate-700 px-3 py-2 text-sm outline-none focus:ring-indigo-500 disabled:opacity-40" />
    </div>
  )
}

function Select({ label, value, options, onChange }: { label: string; value: string; options: string[]; onChange: (v: string) => void }) {
  return (
    <div>
      <label className="text-xs text-slate-500 block mb-1">{label}</label>
      <select value={value} onChange={(e) => onChange(e.target.value)}
        className="w-full rounded-lg bg-slate-800 ring-1 ring-slate-700 px-3 py-2 text-sm outline-none focus:ring-indigo-500">
        {options.map((o) => <option key={o} value={o}>{o}</option>)}
      </select>
    </div>
  )
}
