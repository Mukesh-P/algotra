import { useEffect, useState } from 'react'
import { api } from '../api/client'
import { num } from '../format'
import type { BrokerStatus, Instrument, Summary } from '../types'

export function Universe({
  status,
  onConnect,
  connecting,
}: {
  status: BrokerStatus | null
  onConnect: () => void
  connecting: boolean
}) {
  const [summary, setSummary] = useState<Summary | null>(null)
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<Instrument[]>([])
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)

  async function loadSummary() {
    try {
      setSummary(await api<Summary>('/instruments/summary'))
    } catch (e) {
      setMsg(String(e))
    }
  }
  useEffect(() => {
    loadSummary()
  }, [])

  async function refresh() {
    setBusy(true)
    setMsg('Downloading Angel One scrip master (a few seconds)…')
    try {
      const s = await api<Summary>('/instruments/refresh', { method: 'POST' })
      setSummary(s)
      setMsg(`Loaded ${num(s.total)} NSE/BSE listings — ${num(s.universe)} unique tradable names.`)
    } catch (e) {
      setMsg(String(e))
    } finally {
      setBusy(false)
    }
  }

  async function doSearch(q: string) {
    setQuery(q)
    if (!q.trim()) return setResults([])
    try {
      setResults(await api<Instrument[]>(`/instruments/search?q=${encodeURIComponent(q)}`))
    } catch (e) {
      setMsg(String(e))
    }
  }

  return (
    <div className="space-y-6">
      {msg && (
        <div className="rounded-lg bg-slate-800/60 ring-1 ring-slate-700 px-4 py-3 text-sm text-slate-300">
          {msg}
        </div>
      )}

      <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
        <div className="flex items-center justify-between mb-4">
          <h2 className="font-semibold">Broker connection</h2>
          <button
            onClick={onConnect}
            disabled={connecting}
            className="text-sm font-medium px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50"
          >
            {connecting ? 'Connecting…' : 'Connect to Angel One'}
          </button>
        </div>
        {status ? (
          <dl className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-sm">
            <Stat label="SDK installed" ok={status.sdk_installed} />
            <Stat label="Credentials set" ok={status.configured} />
            <Stat label="Connected" ok={status.connected} />
            <div>
              <dt className="text-slate-500">Account</dt>
              <dd className="font-medium">{status.profile_name ?? '—'}</dd>
            </div>
          </dl>
        ) : (
          <p className="text-sm text-slate-500">Loading…</p>
        )}
        {status?.error && <p className="mt-3 text-xs text-amber-400/90">{status.error}</p>}
      </section>

      <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
        <div className="flex items-center justify-between mb-4">
          <h2 className="font-semibold">Instrument universe</h2>
          <button
            onClick={refresh}
            disabled={busy}
            className="text-sm font-medium px-3 py-1.5 rounded-lg bg-slate-700 hover:bg-slate-600 disabled:opacity-50"
          >
            {busy ? 'Refreshing…' : 'Refresh scrip master'}
          </button>
        </div>
        <dl className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-sm mb-5">
          <Metric label="Total listings" value={summary?.total} />
          <Metric label="NSE" value={summary?.nse} />
          <Metric label="BSE" value={summary?.bse} />
          <Metric label="Unique names" value={summary?.universe} />
        </dl>

        <input
          value={query}
          onChange={(e) => doSearch(e.target.value)}
          placeholder="Search a stock (e.g. RELIANCE, TCS, INFY)…"
          className="w-full rounded-lg bg-slate-800 ring-1 ring-slate-700 px-3 py-2 text-sm outline-none focus:ring-indigo-500"
        />
        {results.length > 0 && (
          <div className="mt-3 overflow-hidden rounded-lg ring-1 ring-slate-800">
            <table className="w-full text-sm">
              <thead className="bg-slate-800/60 text-slate-400 text-left">
                <tr>
                  <th className="px-3 py-2 font-medium">Symbol</th>
                  <th className="px-3 py-2 font-medium">Name</th>
                  <th className="px-3 py-2 font-medium">Exch</th>
                  <th className="px-3 py-2 font-medium">Token</th>
                </tr>
              </thead>
              <tbody>
                {results.map((r) => (
                  <tr key={`${r.exchange}-${r.token}`} className="border-t border-slate-800">
                    <td className="px-3 py-2 font-mono">{r.symbol}</td>
                    <td className="px-3 py-2 text-slate-400">{r.name}</td>
                    <td className="px-3 py-2">{r.exchange}</td>
                    <td className="px-3 py-2 font-mono text-slate-500">{r.token}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}

function Stat({ label, ok }: { label: string; ok: boolean }) {
  return (
    <div>
      <dt className="text-slate-500">{label}</dt>
      <dd className={ok ? 'text-emerald-400 font-medium' : 'text-slate-400 font-medium'}>
        {ok ? 'Yes' : 'No'}
      </dd>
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
