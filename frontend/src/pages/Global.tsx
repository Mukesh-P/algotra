import { useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import { badge, DescriptionModal, type DescData } from './Scanner'

type GRow = {
  rank: number
  symbol: string
  group: string
  price: number
  score: number
  verdict: string
  ret6m_pct: number | null
  rs_rank: number
  adx: number | null
  beta: number | null
}
type GResp = { count: number; market_ok: boolean; groups: string[]; rows: GRow[] }

export function Global() {
  const [rows, setRows] = useState<GRow[]>([])
  const [marketOk, setMarketOk] = useState<boolean | null>(null)
  const [groups, setGroups] = useState<string[]>([])
  const [group, setGroup] = useState('')
  const [search, setSearch] = useState('')
  const [loading, setLoading] = useState(false)
  const [descSym, setDescSym] = useState<string | null>(null)
  const [descData, setDescData] = useState<DescData | null>(null)
  const [descRow, setDescRow] = useState<GRow | null>(null)

  const groupRef = useRef(group)
  const searchRef = useRef(search)
  groupRef.current = group
  searchRef.current = search

  async function load() {
    setLoading(true)
    try {
      const parts: string[] = ['limit=200']
      if (groupRef.current) parts.push(`group=${encodeURIComponent(groupRef.current)}`)
      if (searchRef.current.trim()) parts.push(`q=${encodeURIComponent(searchRef.current.trim())}`)
      const r = await api<GResp>(`/global/scores?${parts.join('&')}`)
      setRows(r.rows)
      setMarketOk(r.market_ok)
      setGroups(r.groups)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load().catch(() => {}) // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [group])
  useEffect(() => {
    const id = setTimeout(() => load().catch(() => {}), 300)
    return () => clearTimeout(id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search])

  async function openDescribe(r: GRow) {
    setDescSym(r.symbol); setDescRow(r); setDescData(null)
    try { setDescData(await api<DescData>(`/scanner/describe?symbol=${encodeURIComponent(r.symbol)}`)) }
    catch { setDescData({ ok: false } as DescData) }
  }

  const max = rows.length ? rows[0].score : 1
  const min = rows.length ? rows[rows.length - 1].score : 0
  const barWidth = (s: number) => (max > min ? 22 + 76 * ((s - min) / (max - min)) : 100)

  return (
    <div className="space-y-5">
      <div className="rounded-lg bg-sky-500/10 ring-1 ring-sky-500/30 px-4 py-2 text-xs text-sky-200/90">
        <b>Global (US) — research only.</b> US energy, large-caps & index/ETFs, priced in USD. Scored on the
        <b> technical model</b> (Trend 40 · Momentum 30 · RS-rank 15 · Risk 15) — no fundamentals (US isn’t on Screener),
        so no ownership/quality factors. Not buyable via your Angel account.
      </div>

      {marketOk === false && (
        <div className="rounded-lg bg-rose-500/10 ring-1 ring-rose-500/40 px-4 py-2 text-xs text-rose-200/90">
          <b>US market risk-off.</b> The S&amp;P 500 is below its 200-day EMA — treat momentum signals with caution.
        </div>
      )}

      <section className="rounded-xl bg-slate-950 ring-1 ring-slate-800 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div>
            <h2 className="text-lg font-bold tracking-widest text-sky-400 uppercase">
              Global{' '}
              {marketOk != null && (
                <span className={'text-[10px] align-middle ' + (marketOk ? 'text-emerald-400' : 'text-rose-400')}>
                  ● S&amp;P {marketOk ? 'ABOVE' : 'BELOW'} 200-EMA
                </span>
              )}
            </h2>
            <p className="text-xs text-slate-500">
              {search.trim() ? `${rows.length} result${rows.length === 1 ? '' : 's'} for “${search.trim()}”`
                : `${rows.length} US assets${group ? ` · ${group}` : ''} · USD`}
            </p>
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            <div className="relative">
              <span className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-500 text-sm pointer-events-none">🔍</span>
              <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search ticker (e.g. XOM)…"
                className="w-48 rounded-lg bg-slate-800 ring-1 ring-slate-700 pl-8 pr-3 py-1.5 text-sm outline-none focus:ring-sky-500" />
            </div>
            <button onClick={() => setGroup('')}
              className={'text-sm px-3 py-1.5 rounded-lg ' + (group === '' ? 'bg-slate-700 text-white' : 'bg-slate-800 text-slate-400 hover:text-slate-200')}>All</button>
            {groups.map((g) => (
              <button key={g} onClick={() => setGroup(g)}
                className={'text-sm px-3 py-1.5 rounded-lg ' + (group === g ? 'bg-slate-700 text-white' : 'bg-slate-800 text-slate-400 hover:text-slate-200')}>{g}</button>
            ))}
          </div>
        </div>

        <div className="flex items-center gap-3 px-2 pb-2 text-xs uppercase tracking-widest text-slate-500">
          <div className="w-9">#</div>
          <div className="w-24">Ticker</div>
          <div className="w-24">Group</div>
          <div className="w-20 text-right">Price</div>
          <div className="w-[84px] text-center">Rating</div>
          <div className="w-14 text-right">RS</div>
          <div className="w-14 text-right">β</div>
          <div className="flex-1 text-right pr-1">Score</div>
        </div>

        <div className="divide-y divide-slate-800/70">
          {rows.map((r) => (
            <div key={r.symbol} className="flex items-center gap-3 px-2 py-2">
              <div className="w-9 text-slate-600 tabular-nums">#{r.rank}</div>
              <div className="w-24 font-mono font-bold text-sky-300 flex items-center gap-1">
                <span>{r.symbol}</span>
                <button onClick={() => openDescribe(r)} title="Company description & price chart"
                  className="text-[11px] text-slate-500 hover:text-sky-400 leading-none">ⓘ</button>
              </div>
              <div className="w-24 text-xs text-slate-400">{r.group}</div>
              <div className="w-20 text-right tabular-nums text-slate-300">${r.price}</div>
              <div className="w-[84px] text-center">
                <span className={'text-[10px] font-semibold px-1.5 py-0.5 rounded ring-1 whitespace-nowrap ' + badge(r.verdict)}>{r.verdict}</span>
              </div>
              <div className="w-14 text-right tabular-nums text-slate-400 text-xs">{r.rs_rank}</div>
              <div className="w-14 text-right tabular-nums text-slate-500 text-xs">{r.beta ?? '—'}</div>
              <div className="flex-1 flex items-center justify-end gap-2">
                <div className="flex-1 h-2.5 max-w-[200px] rounded-full bg-slate-800/60 overflow-hidden">
                  <div className="h-full rounded-full bg-gradient-to-r from-sky-800 via-sky-500 to-sky-300"
                    style={{ width: `${barWidth(r.score)}%` }} />
                </div>
                <div className="w-14 text-right font-bold tabular-nums text-sky-300">{r.score.toFixed(1)}</div>
              </div>
            </div>
          ))}
          {rows.length === 0 && !loading && (
            <div className="px-2 py-8 text-center text-sm text-slate-500">
              {search.trim() ? `No US ticker matches “${search.trim()}”.` : 'No US data cached yet.'}
            </div>
          )}
        </div>
      </section>

      {descSym && (
        <DescriptionModal d={descData} rating={descRow?.verdict} score={descRow?.score}
          loading={descData == null}
          onClose={() => { setDescSym(null); setDescData(null); setDescRow(null) }} />
      )}
    </div>
  )
}
