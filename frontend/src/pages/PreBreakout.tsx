import { useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import { DescriptionModal, type DescData } from './Scanner'

type PBRow = {
  rank: number
  symbol: string
  price: number
  exchange: string | null
  score: number
  setup: string
  rs_rank: number
  rsi: number | null
  dist_high_pct: number | null
  range7_pct: number | null
  vol_ratio: number | null
  contracting: boolean
}
type PBResp = { count: number; rows: PBRow[] }

function setupBadge(s: string) {
  switch (s) {
    case 'Primed': return 'bg-emerald-500/25 text-emerald-200 ring-emerald-400/60 font-bold'
    case 'Coiling': return 'bg-sky-500/20 text-sky-300 ring-sky-500/50'
    case 'Building': return 'bg-slate-600/50 text-slate-300 ring-slate-500/50'
    default: return 'bg-slate-800 text-slate-500 ring-slate-700'
  }
}

export function PreBreakout() {
  const [rows, setRows] = useState<PBRow[]>([])
  const [count, setCount] = useState(0)
  const [search, setSearch] = useState('')
  const [minScore, setMinScore] = useState(66)  // default: Coiling & above
  const [minPrice, setMinPrice] = useState(0)
  const [maxPrice, setMaxPrice] = useState(0)
  const [loading, setLoading] = useState(false)
  const [descSym, setDescSym] = useState<string | null>(null)
  const [descData, setDescData] = useState<DescData | null>(null)
  const [descRow, setDescRow] = useState<PBRow | null>(null)

  const searchRef = useRef(search)
  const minRef = useRef(minScore)
  const minPriceRef = useRef(minPrice)
  const maxPriceRef = useRef(maxPrice)
  searchRef.current = search
  minRef.current = minScore
  minPriceRef.current = minPrice
  maxPriceRef.current = maxPrice

  async function load() {
    setLoading(true)
    try {
      const parts = ['limit=300', `min_score=${minRef.current}`]
      if (searchRef.current.trim()) parts.push(`q=${encodeURIComponent(searchRef.current.trim())}`)
      if (minPriceRef.current > 0) parts.push(`min_price=${minPriceRef.current}`)
      if (maxPriceRef.current > 0) parts.push(`max_price=${maxPriceRef.current}`)
      const r = await api<PBResp>(`/prebreakout/scores?${parts.join('&')}`)
      setRows(r.rows)
      setCount(r.count)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load().catch(() => {}) // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [minScore])
  useEffect(() => {
    const id = setTimeout(() => load().catch(() => {}), 300)
    return () => clearTimeout(id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search, minPrice, maxPrice])

  async function openDescribe(r: PBRow) {
    setDescSym(r.symbol); setDescRow(r); setDescData(null)
    try { setDescData(await api<DescData>(`/scanner/describe?symbol=${encodeURIComponent(r.symbol)}`)) }
    catch { setDescData({ ok: false } as DescData) }
  }

  const max = rows.length ? rows[0].score : 1
  const min = rows.length ? rows[rows.length - 1].score : 0
  const barWidth = (s: number) => (max > min ? 22 + 76 * ((s - min) / (max - min)) : 100)

  return (
    <div className="space-y-5">
      <div className="rounded-lg bg-violet-500/10 ring-1 ring-violet-500/30 px-4 py-2.5 text-xs text-violet-200/90">
        <b>Low-Volatility Consolidation screen.</b> Finds liquid stocks going <b>quiet</b> — volatility contracting,
        volume drying up, price tightening under resistance. Use it as a <b>watchlist for potential breakouts</b>:
        wait for a name to actually break its consolidation high on heavy volume (the trigger), then decide.
      </div>
      <div className="rounded-lg bg-rose-500/10 ring-1 ring-rose-500/40 px-4 py-2 text-[11px] text-rose-200/90">
        ⚠️ <b>Backtested — the coil itself does NOT predict a pop.</b> Over 2019→now, a “Primed” coil hit +5% within
        10 days only <b>23%</b> of the time vs <b>38%</b> for a random liquid stock — quiet stocks tend to <i>stay</i> quiet.
        So this is <b>not a buy signal</b> on its own; it’s consolidation context. Never buy just because a stock is here.
      </div>

      <section className="rounded-xl bg-slate-950 ring-1 ring-slate-800 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div>
            <h2 className="text-lg font-bold tracking-widest text-violet-400 uppercase">Pre-Breakout</h2>
            <p className="text-xs text-slate-500">
              {search.trim() ? `${count} result${count === 1 ? '' : 's'} for “${search.trim()}”`
                : `${count} coiled setups${loading ? ' · loading…' : ''}`}
            </p>
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            <div className="relative">
              <span className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-500 text-sm pointer-events-none">🔍</span>
              <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search ticker…"
                className="w-48 rounded-lg bg-slate-800 ring-1 ring-slate-700 pl-8 pr-3 py-1.5 text-sm outline-none focus:ring-violet-500" />
            </div>
            <select value={minScore} onChange={(e) => setMinScore(Number(e.target.value))}
              className="rounded-lg bg-slate-800 ring-1 ring-slate-700 px-2 py-1.5 text-sm outline-none focus:ring-violet-500">
              <option value={80}>★ Primed only (≥80)</option>
              <option value={66}>Coiling &amp; above (≥66)</option>
              <option value={50}>Building &amp; above (≥50)</option>
              <option value={0}>All</option>
            </select>
            <label className="text-xs text-slate-500">Price ₹</label>
            <input type="number" value={minPrice || ''} placeholder="min" onChange={(e) => setMinPrice(Number(e.target.value))}
              className="w-20 rounded-lg bg-slate-800 ring-1 ring-slate-700 px-2 py-1.5 text-sm outline-none focus:ring-violet-500" />
            <span className="text-slate-600">–</span>
            <input type="number" value={maxPrice || ''} placeholder="max" onChange={(e) => setMaxPrice(Number(e.target.value))}
              className="w-20 rounded-lg bg-slate-800 ring-1 ring-slate-700 px-2 py-1.5 text-sm outline-none focus:ring-violet-500" />
          </div>
        </div>

        <div className="flex items-center gap-3 px-2 pb-2 text-xs uppercase tracking-widest text-slate-500">
          <div className="w-9">#</div>
          <div className="w-28">Ticker</div>
          <div className="w-20 text-right">Price</div>
          <div className="w-[84px] text-center">Setup</div>
          <div className="w-14 text-right" title="RSI (reset zone 45–60 is ideal)">RSI</div>
          <div className="w-16 text-right" title="Distance from 20-day high (coiling just under it)">Δ HIGH</div>
          <div className="w-16 text-right" title="7-day price range (tighter = more coiled)">7D RNG</div>
          <div className="w-14 text-right" title="5d vs 20d volume (below 1 = drying up)">VOL</div>
          <div className="flex-1 text-right pr-1">Score</div>
        </div>

        <div className="divide-y divide-slate-800/70">
          {rows.map((r) => (
            <div key={r.symbol} className="flex items-center gap-3 px-2 py-2">
              <div className="w-9 text-slate-600 tabular-nums">#{r.rank}</div>
              <div className="w-28 font-mono font-bold text-violet-300 flex items-center gap-1">
                <span className="truncate">{r.symbol.replace('-EQ', '')}</span>
                {r.exchange === 'BSE' && <span className="text-[8px] font-bold px-1 rounded bg-violet-500/30 text-violet-300 ring-1 ring-violet-500/40">BSE</span>}
                <button onClick={() => openDescribe(r)} title="Company description & price chart"
                  className="text-[11px] text-slate-500 hover:text-violet-300 leading-none">ⓘ</button>
              </div>
              <div className="w-20 text-right tabular-nums text-slate-300">{r.price}</div>
              <div className="w-[84px] text-center">
                <span className={'text-[10px] font-semibold px-1.5 py-0.5 rounded ring-1 whitespace-nowrap ' + setupBadge(r.setup)}>{r.setup}</span>
              </div>
              <div className="w-14 text-right tabular-nums text-slate-400 text-xs">{r.rsi ?? '—'}</div>
              <div className="w-16 text-right tabular-nums text-slate-400 text-xs">{r.dist_high_pct != null ? `${r.dist_high_pct}%` : '—'}</div>
              <div className="w-16 text-right tabular-nums text-slate-400 text-xs">{r.range7_pct != null ? `${r.range7_pct}%` : '—'}</div>
              <div className={'w-14 text-right tabular-nums text-xs ' + (r.vol_ratio != null && r.vol_ratio < 1 ? 'text-emerald-400' : 'text-slate-500')}>{r.vol_ratio ?? '—'}</div>
              <div className="flex-1 flex items-center justify-end gap-2">
                <div className="flex-1 h-2.5 max-w-[200px] rounded-full bg-slate-800/60 overflow-hidden">
                  <div className="h-full rounded-full bg-gradient-to-r from-violet-800 via-violet-500 to-violet-300"
                    style={{ width: `${barWidth(r.score)}%` }} />
                </div>
                <div className="w-14 text-right font-bold tabular-nums text-violet-300">{r.score.toFixed(0)}</div>
              </div>
            </div>
          ))}
          {rows.length === 0 && !loading && (
            <div className="px-2 py-8 text-center text-sm text-slate-500">
              {search.trim() ? `No coiled setup matches “${search.trim()}”.` : 'No setups at this threshold.'}
            </div>
          )}
        </div>
      </section>

      {descSym && (
        <DescriptionModal d={descData} rating={descRow?.setup} score={descRow?.score}
          loading={descData == null}
          onClose={() => { setDescSym(null); setDescData(null); setDescRow(null) }} />
      )}
    </div>
  )
}
