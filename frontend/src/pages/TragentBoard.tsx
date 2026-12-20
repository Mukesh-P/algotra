import { useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import type { ScoreRow, TragentStatus } from '../types'
import { badge, DescriptionModal, type DescData } from './Scanner'

const REFRESH_MS = 15000

type AceStatus = {
  investors_tracked: number
  holdings_rows: number
  symbols_covered: number
  investors_with_holdings: number
  source?: string | null
  note: string
}
type Resp = { count: number; rows: ScoreRow[]; status: TragentStatus; ace_status?: AceStatus }

function stanceBadge(s?: string | null) {
  switch (s) {
    case 'tailwind': return 'bg-emerald-500/15 text-emerald-300 ring-emerald-500/40'
    case 'headwind': return 'bg-rose-500/15 text-rose-300 ring-rose-500/40'
    default: return 'bg-slate-700/60 text-slate-400 ring-slate-600'
  }
}

function fmtWhen(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (isNaN(d.getTime())) return iso
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}
function fmtAge(sec?: number | null): string {
  if (sec == null) return ''
  const m = Math.round(sec / 60)
  return m < 1 ? 'just now' : m < 60 ? `${m}m ago` : `${Math.round(m / 60)}h ago`
}

export function TragentBoard() {
  const [rows, setRows] = useState<ScoreRow[]>([])
  const [count, setCount] = useState(0)
  const [st, setSt] = useState<TragentStatus | null>(null)
  const [ace, setAce] = useState<AceStatus | null>(null)
  const [search, setSearch] = useState('')
  const [minPrice, setMinPrice] = useState(0)
  const [maxPrice, setMaxPrice] = useState(0)
  const [aceOnly, setAceOnly] = useState(false)
  const [breakoutOnly, setBreakoutOnly] = useState(false)
  const [loading, setLoading] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [descSym, setDescSym] = useState<string | null>(null)
  const [descData, setDescData] = useState<DescData | null>(null)
  const [descRow, setDescRow] = useState<ScoreRow | null>(null)
  const searchRef = useRef(search)
  const minPriceRef = useRef(minPrice)
  const maxPriceRef = useRef(maxPrice)
  searchRef.current = search
  minPriceRef.current = minPrice
  maxPriceRef.current = maxPrice

  async function load() {
    setLoading(true)
    try {
      const parts = ['limit=100']
      if (searchRef.current.trim()) parts.push(`q=${encodeURIComponent(searchRef.current.trim())}`)
      if (minPriceRef.current > 0) parts.push(`min_price=${minPriceRef.current}`)
      if (maxPriceRef.current > 0) parts.push(`max_price=${maxPriceRef.current}`)
      const r = await api<Resp>(`/scanner/tragent/scores?${parts.join('&')}`)
      setRows(r.rows)
      setCount(r.count)
      setSt(r.status)
      setAce(r.ace_status ?? null)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load().catch(() => {})
    const id = setInterval(() => load().catch(() => {}), REFRESH_MS)
    return () => clearInterval(id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  useEffect(() => {
    const id = setTimeout(() => load().catch(() => {}), 300)
    return () => clearTimeout(id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search, minPrice, maxPrice])

  async function refreshTragent() {
    setRefreshing(true)
    try { await api('/scanner/tragent/refresh', { method: 'POST' }) } catch { /* surfaced in strip */ }
    await load().catch(() => {})
    setRefreshing(false)
  }

  async function openDescribe(r: ScoreRow) {
    setDescSym(r.symbol); setDescRow(r); setDescData(null)
    try { setDescData(await api<DescData>(`/scanner/describe?symbol=${encodeURIComponent(r.symbol)}`)) }
    catch { setDescData({ ok: false } as DescData) }
  }

  const shown = rows.filter((r) =>
    (!aceOnly || (r.ace_investors != null && r.ace_investors.length > 0)) &&
    (!breakoutOnly || !!r.breakout_trigger))
  const scores = shown.length ? shown.map((r) => r.score ?? 0) : [1]
  const max = Math.max(...scores)
  const min = Math.min(...scores)
  const barWidth = (s: number) => (max > min ? 22 + 76 * ((s - min) / (max - min)) : 100)
  const stale = st != null && st.freshness_factor < 1

  return (
    <div className="space-y-5">
      <div className="rounded-lg bg-sky-500/10 ring-1 ring-sky-500/30 px-4 py-2.5 text-xs text-sky-200/90">
        <b>Tragent Agent view.</b> The stocks Tragent has a sector view on, scored by Algotra's <b>Final</b> all-factor
        formula and ranked by it — Tragent's macro stance rides along as context. <b className="text-amber-300">★</b> = held
        by a tracked ace investor · <b className="text-fuchsia-300">⚡</b> = a pre-breakout coil now breaking its
        consolidation high. Separate, <b>read-only</b> board; the plain Scanner and paper trading are unaffected.
      </div>

      {/* Honest caveat — Tragent's own track record */}
      <div className="rounded-lg bg-rose-500/10 ring-1 ring-rose-500/40 px-4 py-2 text-[11px] text-rose-200/90">
        ⚠️ <b>Not validated.</b> {st?.caveat
          ?? "Tragent's sector ranking has no demonstrated predictive power (information coefficient ≈ 0). Treat this as a research lens, not a buy signal."}
      </div>

      {/* Freshness / status strip */}
      {st && (
        <div className={'rounded-lg px-4 py-2 text-[11px] ring-1 ' +
          (!st.enabled ? 'bg-slate-800/60 ring-slate-700 text-slate-400'
            : stale ? 'bg-amber-500/10 ring-amber-500/40 text-amber-200/90'
              : 'bg-emerald-500/10 ring-emerald-500/30 text-emerald-200/90')}>
          {!st.enabled ? (
            <>Overlay <b>disabled</b> — set <code className="text-slate-300">TRAGENT_ENABLED=true</code> and restart the backend to populate this board.</>
          ) : (
            <>
              Mode <b>{st.mode}</b> · tilt cap <b>±{st.max_tilt_points}</b> pts · {st.symbols_mapped} symbols across {st.sectors_available} sectors ·
              cutoff <b>{st.cutoff_date ?? '—'}</b> · freshness <b>{st.freshness_factor.toFixed(2)}</b>
              {stale && <> — <b>tilt {st.freshness_factor === 0 ? 'dropped' : 'decayed'}</b>: {st.freshness}. Showing Tragent's sector view for reference; refresh Tragent's data to restore the ranking tilt.</>}
              {st.last_error && <> · <span className="text-rose-300">last error: {st.last_error}</span></>}
            </>
          )}
        </div>
      )}

      {/* Ace-investor data status */}
      {ace && (
        <div className="rounded-lg bg-slate-800/60 ring-1 ring-slate-700 px-4 py-2 text-[11px] text-slate-400">
          {ace.holdings_rows === 0 ? (
            <><b className="text-amber-300">★ Ace investors:</b> {ace.investors_tracked} tracked, holdings table empty —
              no source wired. The ★ badge stays off until real holdings land; nothing is guessed.</>
          ) : (
            <><b className="text-amber-300">★ Ace investors:</b> {ace.holdings_rows} holdings across{' '}
              {ace.investors_with_holdings} investors from <b>{ace.source ?? 'a public source'}</b> (quarterly ≥1%
              disclosures). They mostly hold small/mid-caps, so few overlap Tragent's large-caps — hit <b>★ Ace</b> to
              see the ones that do.</>
          )}
        </div>
      )}

      <section className="rounded-xl bg-slate-950 ring-1 ring-slate-800 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div>
            <h2 className="text-lg font-bold tracking-widest text-sky-400 uppercase">Tragent</h2>
            <p className="text-xs text-slate-500">
              {search.trim() ? `${shown.length} result${shown.length === 1 ? '' : 's'} for “${search.trim()}”`
                : `${shown.length}${(aceOnly || breakoutOnly) ? ` of ${count}` : ''} agent-ranked stocks${loading ? ' · loading…' : ''}`}
            </p>
            {st && st.enabled && (
              <p className="text-[11px] mt-0.5 flex items-center gap-1.5 text-slate-500">
                <span>Tragent updated {fmtWhen(st.generated_at)}{st.overlay_age_seconds != null ? ` · pulled ${fmtAge(st.overlay_age_seconds)}` : ''}</span>
                <button onClick={refreshTragent} disabled={refreshing} title="Force Tragent to re-pull its overlay now"
                  className="text-slate-500 hover:text-sky-400 underline decoration-dotted disabled:opacity-50">
                  {refreshing ? 'refreshing…' : 'refresh'}
                </button>
              </p>
            )}
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            <div className="relative">
              <span className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-500 text-sm pointer-events-none">🔍</span>
              <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search ticker…"
                className="w-40 rounded-lg bg-slate-800 ring-1 ring-slate-700 pl-8 pr-3 py-1.5 text-sm outline-none focus:ring-sky-500" />
            </div>
            <label className="text-xs text-slate-500">Price ₹</label>
            <input type="number" value={minPrice || ''} placeholder="min" onChange={(e) => setMinPrice(Number(e.target.value))}
              className="w-20 rounded-lg bg-slate-800 ring-1 ring-slate-700 px-2 py-1.5 text-sm outline-none focus:ring-sky-500" />
            <span className="text-slate-600">–</span>
            <input type="number" value={maxPrice || ''} placeholder="max" onChange={(e) => setMaxPrice(Number(e.target.value))}
              className="w-20 rounded-lg bg-slate-800 ring-1 ring-slate-700 px-2 py-1.5 text-sm outline-none focus:ring-sky-500" />
            <button onClick={() => setAceOnly((v) => !v)} title="Only stocks held by a tracked ace investor"
              className={'rounded-lg px-2.5 py-1.5 text-sm font-semibold ring-1 transition ' +
                (aceOnly ? 'bg-amber-500/20 text-amber-300 ring-amber-500/50' : 'bg-slate-800 text-slate-400 ring-slate-700 hover:text-slate-200')}>
              ★ Ace
            </button>
            <button onClick={() => setBreakoutOnly((v) => !v)} title="Only coils breaking their consolidation high now"
              className={'rounded-lg px-2.5 py-1.5 text-sm font-semibold ring-1 transition ' +
                (breakoutOnly ? 'bg-fuchsia-500/20 text-fuchsia-300 ring-fuchsia-500/50' : 'bg-slate-800 text-slate-400 ring-slate-700 hover:text-slate-200')}>
              ⚡ Breakouts
            </button>
          </div>
        </div>

        <div className="flex items-center gap-3 px-2 pb-2 text-xs uppercase tracking-widest text-slate-500">
          <div className="w-9">#</div>
          <div className="w-36">Sym</div>
          <div className="w-16 text-right">Price</div>
          <div className="w-32">Sector</div>
          <div className="w-[92px] text-center" title="Tragent's macro stance for the sector (context, not the ranker)">Stance</div>
          <div className="w-[84px] text-center">Rating</div>
          <div className="flex-1 text-right pr-1" title="Algotra Final all-factor score (0–100)">Final</div>
        </div>

        <div className="divide-y divide-slate-800/70">
          {shown.map((r) => (
            <div key={r.symbol} className="flex items-center gap-3 px-2 py-2">
              <div className="w-9 text-slate-600 tabular-nums">#{r.rank}</div>
              <div className="w-36 font-mono font-bold text-sky-300 flex items-center gap-1">
                {r.ace_investors && r.ace_investors.length > 0 && (
                  <span className="text-amber-400" title={`Held by ${r.ace_investors.length}: ${r.ace_investors.join(', ')}`}>★</span>
                )}
                {r.breakout_trigger && (
                  <span className="text-fuchsia-400" title={`Breaking its pre-breakout consolidation high (${r.pb_setup}${r.pb_dist_high_pct != null ? `, Δhigh ${r.pb_dist_high_pct}%` : ''})`}>⚡</span>
                )}
                <span className="truncate">{r.symbol.replace('-EQ', '')}</span>
                {r.exchange === 'BSE' && <span className="text-[8px] font-bold px-1 rounded bg-violet-500/30 text-violet-300 ring-1 ring-violet-500/40">BSE</span>}
                <button onClick={() => openDescribe(r)} title="Company description & price chart"
                  className="text-[11px] text-slate-500 hover:text-sky-300 leading-none">ⓘ</button>
              </div>
              <div className="w-16 text-right tabular-nums text-slate-300">{r.price}</div>
              <div className="w-32 text-xs text-slate-400 truncate"
                title={r.tragent_sector ? `${r.tragent_sector} — ${r.tragent_sector_source === 'industry' ? "mapped from the stock's Screener industry (coarser than Tragent's curated list)" : "Tragent's curated ticker map"}` : ''}>
                {r.tragent_sector ?? '—'}{r.tragent_sector_source === 'industry' && <span className="text-slate-600"> ·ind</span>}
              </div>
              <div className="w-[92px] text-center">
                <span className={'text-[10px] font-semibold px-1.5 py-0.5 rounded ring-1 whitespace-nowrap ' + stanceBadge(r.tragent_stance)}>
                  {r.tragent_stance ?? '—'}
                </span>
              </div>
              <div className="w-[84px] text-center">
                <span className={'text-[10px] font-semibold px-1.5 py-0.5 rounded ring-1 whitespace-nowrap ' + badge(r.verdict)}>{r.verdict}</span>
              </div>
              <div className="flex-1 flex items-center justify-end gap-2">
                <div className="flex-1 h-2.5 max-w-[200px] rounded-full bg-slate-800/60 overflow-hidden">
                  <div className="h-full rounded-full bg-gradient-to-r from-sky-800 via-sky-500 to-sky-300"
                    style={{ width: `${barWidth(r.score ?? 0)}%` }} />
                </div>
                <div className="w-12 text-right font-bold tabular-nums text-sky-300">{r.score?.toFixed(1) ?? '—'}</div>
              </div>
            </div>
          ))}
          {shown.length === 0 && !loading && (
            <div className="px-2 py-8 text-center text-sm text-slate-500">
              {st && !st.enabled
                ? 'Overlay is disabled — enable Tragent and restart the backend.'
                : aceOnly ? 'No covered stock has ace-investor holdings yet (holdings table is empty).'
                  : breakoutOnly ? 'No covered coil is breaking its consolidation high right now.'
                    : search.trim() ? `No Tragent-covered stock matches “${search.trim()}”.`
                      : 'No agent-ranked stocks — Tragent overlay unavailable or has no covered symbols.'}
            </div>
          )}
        </div>
      </section>

      {descSym && (
        <DescriptionModal d={descData} rating={descRow?.verdict} score={descRow?.score ?? undefined}
          loading={descData == null}
          onClose={() => { setDescSym(null); setDescData(null); setDescRow(null) }} />
      )}
    </div>
  )
}
