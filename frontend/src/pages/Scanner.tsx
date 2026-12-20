import { useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import { money, safeUrl } from '../format'
import type { NewsIntel, PositionsData, ScoreRow } from '../types'

const REFRESH_MS = 15000

export function badge(rating: string) {
  switch (rating) {
    case 'Strong Buy': return 'bg-emerald-500/25 text-emerald-200 ring-emerald-400/60 font-bold'
    case 'Buy': return 'bg-green-500/15 text-green-300 ring-green-500/40'
    case 'Hold': return 'bg-amber-500/15 text-amber-300 ring-amber-500/40'
    case 'Avoid': return 'bg-rose-500/15 text-rose-300 ring-rose-500/40'
    case 'Stale price': return 'bg-rose-500/10 text-rose-300/80 ring-rose-500/30'
    case 'Data issue': return 'bg-orange-500/15 text-orange-300 ring-orange-500/40'
    case 'New listing': return 'bg-sky-500/15 text-sky-300 ring-sky-500/40'
    // Neutral + any legacy value
    default: return 'bg-slate-700/60 text-slate-300 ring-slate-600'
  }
}

const RATING_RANK: Record<string, number> = { 'Avoid': 0, 'Neutral': 1, 'Hold': 2, 'Buy': 3, 'Strong Buy': 4 }

const HOLD_SEGMENTS: { key: 'promoter' | 'fii' | 'dii' | 'public' | 'others'; label: string; color: string }[] = [
  { key: 'promoter', label: 'Promoter', color: '#34d399' }, // emerald
  { key: 'fii', label: 'FII', color: '#38bdf8' },           // sky
  { key: 'dii', label: 'DII', color: '#a78bfa' },           // violet
  { key: 'public', label: 'Public', color: '#94a3b8' },     // slate-400
  { key: 'others', label: 'Others', color: '#475569' },     // slate-600
]

// Stacked shareholding bar (Promoter · FII · DII · Public · Others). When
// Public/Others haven't been scraped yet, the leftover float is shown as one
// combined "Public & Others" segment so the bar still totals ~100%.
function HoldingBar(r: ScoreRow) {
  const known = ['promoter', 'fii', 'dii'].some((k) => r[k as 'promoter'] != null)
  if (!known) return <span className="text-slate-600">—</span>

  const prom = r.promoter ?? 0, fii = r.fii ?? 0, dii = r.dii ?? 0
  const rest = Math.max(0, 100 - prom - fii - dii)
  const segs =
    r.public == null && r.others == null
      ? [
          { label: 'Promoter', color: '#34d399', v: prom },
          { label: 'FII', color: '#38bdf8', v: fii },
          { label: 'DII', color: '#a78bfa', v: dii },
          { label: 'Public & Others', color: '#64748b', v: rest },
        ]
      : HOLD_SEGMENTS.map((s) => ({ label: s.label, color: s.color, v: (r[s.key] as number | null) ?? 0 }))

  const total = segs.reduce((a, s) => a + s.v, 0) || 1
  const tip = segs.map((s) => `${s.label} ${s.v.toFixed(1)}%`).join(' · ')
  return (
    <div className="flex items-center gap-1.5" title={tip}>
      <div className="flex h-2.5 w-16 overflow-hidden rounded-sm ring-1 ring-slate-700/70">
        {segs.map((s, i) => (
          <div key={i} style={{ width: `${(s.v / total) * 100}%`, background: s.color }} />
        ))}
      </div>
      <span className="tabular-nums text-[10px] text-slate-400">
        <span style={{ color: '#34d399' }}>{prom.toFixed(0)}</span>/
        <span style={{ color: '#38bdf8' }}>{fii.toFixed(0)}</span>/
        <span style={{ color: '#a78bfa' }}>{dii.toFixed(0)}</span>
      </span>
    </div>
  )
}

export type DescData = {
  ok: boolean
  symbol: string
  name: string
  exchange: string
  company: { summary?: string; sector?: string; industry?: string; website?: string; market_cap?: number; employees?: number; hq?: string }
  stats: { current?: number; high_52w?: number; low_52w?: number; ret_1m?: number; ret_6m?: number; ret_1y?: number; from_high?: number }
  fundamentals: { pe?: number; roe?: number; roce?: number; pledge?: number; promoter?: number; fii?: number; dii?: number; public?: number; others?: number } | null
  chart: { date: string; close: number }[]
}

function fmtCr(v?: number) {
  if (!v) return '—'
  const cr = v / 1e7
  return cr >= 1000 ? `₹${(cr / 1000).toFixed(2)} L Cr` : `₹${cr.toLocaleString('en-IN', { maximumFractionDigits: 0 })} Cr`
}
function pctColor(v?: number) {
  if (v == null) return 'text-slate-400'
  return v >= 0 ? 'text-emerald-400' : 'text-rose-400'
}

// Self-contained SVG price chart (no external chart lib — CSP-safe).
function PriceChart({ data }: { data: { date: string; close: number }[] }) {
  if (!data || data.length < 2) return <div className="text-xs text-slate-500 py-8 text-center">No price history cached.</div>
  const W = 640, H = 200, pad = 6
  const closes = data.map((d) => d.close)
  const min = Math.min(...closes), max = Math.max(...closes)
  const span = max - min || 1
  const x = (i: number) => (i / (data.length - 1)) * (W - pad * 2) + pad
  const y = (c: number) => H - pad - ((c - min) / span) * (H - pad * 2)
  const line = data.map((d, i) => `${i === 0 ? 'M' : 'L'}${x(i).toFixed(1)},${y(d.close).toFixed(1)}`).join(' ')
  const area = `${line} L${x(data.length - 1).toFixed(1)},${H} L${x(0).toFixed(1)},${H} Z`
  const up = closes[closes.length - 1] >= closes[0]
  const col = up ? '#34d399' : '#f43f5e'
  return (
    <div>
      <div className="flex justify-between text-[10px] text-slate-500 mb-0.5">
        <span>▲ {max.toLocaleString('en-IN')}</span>
        <span>{data.length} bars · {data[0].date} → {data[data.length - 1].date}</span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="w-full" style={{ height: 180 }}>
        <defs>
          <linearGradient id="pcg" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={col} stopOpacity="0.3" />
            <stop offset="100%" stopColor={col} stopOpacity="0" />
          </linearGradient>
        </defs>
        <path d={area} fill="url(#pcg)" />
        <path d={line} fill="none" stroke={col} strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
      </svg>
      <div className="text-[10px] text-slate-500 mt-0.5">▼ {min.toLocaleString('en-IN')}</div>
    </div>
  )
}

export type EntryInfo = {
  buy_price?: number | null
  ideal_buy?: number | null
  target_price?: number | null
  stop_price?: number | null
  rrr?: number | null
  extended_pct?: number | null
  in_buy_zone?: boolean
  entry_action?: string | null
}

export function DescriptionModal({ d, rating, score, entry, news, loading, onClose, onBuy }: { d: DescData | null; rating?: string; score?: number; entry?: EntryInfo; news?: NewsIntel | null; loading: boolean; onClose: () => void; onBuy?: () => void }) {
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/70 p-4 overflow-y-auto" onClick={onClose}>
      <div className="w-full max-w-2xl rounded-2xl bg-slate-900 ring-1 ring-slate-700 shadow-2xl my-8" onClick={(e) => e.stopPropagation()}>
        {loading || !d ? (
          <div className="p-10 text-center text-slate-400">Loading…</div>
        ) : !d.ok ? (
          <div className="p-10 text-center text-rose-400">Couldn’t load this stock.</div>
        ) : (
          <div className="p-6 space-y-5">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="flex items-center gap-2 flex-wrap">
                  <h3 className="text-xl font-bold text-white">{d.name}</h3>
                  {rating && (
                    <span className={'text-[11px] font-semibold px-2 py-0.5 rounded ring-1 whitespace-nowrap ' + badge(rating)}>
                      {rating}{score != null ? ` · ${score.toFixed(1)}` : ''}
                    </span>
                  )}
                </div>
                <div className="text-xs text-slate-400 mt-0.5">
                  <span className="font-mono text-emerald-300">{d.symbol.replace('-EQ', '')}</span>
                  <span className="ml-1 text-slate-600">· {d.exchange}</span>
                  {d.company.sector && <span className="ml-2">{d.company.sector}{d.company.industry ? ` · ${d.company.industry}` : ''}</span>}
                </div>
              </div>
              <button onClick={onClose} className="text-slate-500 hover:text-slate-200 text-xl leading-none">✕</button>
            </div>

            {entry && entry.buy_price != null && (
              <div className={'rounded-lg px-4 py-3 ring-1 ' + (entry.in_buy_zone ? 'bg-emerald-500/10 ring-emerald-500/30' : 'bg-amber-500/10 ring-amber-500/30')}>
                <div className="text-[10px] uppercase tracking-widest text-slate-400 mb-1">Entry &amp; exit</div>
                <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 text-sm">
                  <span className="text-slate-300">Buy ≤ <b className="text-emerald-300">₹{entry.buy_price}</b></span>
                  <span className="text-slate-500">ideal ₹{entry.ideal_buy}</span>
                  <span className="text-slate-400">target <b className="text-sky-300">₹{entry.target_price}</b></span>
                  <span className="text-slate-400">stop <b className="text-rose-300">₹{entry.stop_price}</b></span>
                  {entry.rrr != null && (
                    <span className="text-slate-500">R:R <b className={entry.rrr >= 2 ? 'text-emerald-300' : 'text-amber-300'}>{entry.rrr}×</b></span>
                  )}
                </div>
                <div className={'text-xs mt-1.5 font-medium ' + (entry.in_buy_zone ? 'text-emerald-300' : 'text-amber-300')}>
                  {entry.in_buy_zone ? '✓ In buy zone — fair entry at the current price.' : `⚠ ${entry.entry_action}`}
                </div>
                <div className="text-[10px] text-slate-500 mt-1">Entry/exit discipline (buy on a pullback to trend support; target = prior high or +3 ATR; stop below trend). Risk management, not a prediction — a strong stock may simply not pull back.</div>
              </div>
            )}

            {news && news.material_count > 0 ? (
              <div className={'rounded-lg px-4 py-3 ring-1 ' + (news.direction === 'BULLISH' ? 'bg-emerald-500/10 ring-emerald-500/30' : news.direction === 'BEARISH' ? 'bg-rose-500/10 ring-rose-500/30' : 'bg-slate-800/60 ring-slate-700')}>
                <div className="flex items-center justify-between mb-1">
                  <span className="text-[10px] uppercase tracking-widest text-slate-400">📣 News intelligence · live</span>
                  <span className="text-[10px] text-slate-500">{news.as_of}</span>
                </div>
                <div className="flex items-baseline gap-3 text-sm">
                  <span className="text-slate-300">NIS <b className={news.direction === 'BULLISH' ? 'text-emerald-300' : news.direction === 'BEARISH' ? 'text-rose-300' : 'text-slate-300'}>{news.nis}</b>/100</span>
                  <span className={'text-xs font-semibold ' + (news.direction === 'BULLISH' ? 'text-emerald-300' : news.direction === 'BEARISH' ? 'text-rose-300' : 'text-slate-400')}>{news.direction}</span>
                  <span className="text-xs text-slate-500">{news.material_count} material headline{news.material_count === 1 ? '' : 's'} · last 7d</span>
                </div>
                <ul className="mt-2 space-y-1">
                  {news.headlines.map((h, i) => (
                    <li key={i} className="text-xs text-slate-300 flex gap-2">
                      <span className={h.impact > 0 ? 'text-emerald-400' : 'text-rose-400'}>{h.impact > 0 ? '▲' : '▼'}</span>
                      <span className="flex-1">{h.title}</span>
                      <span className="text-slate-500 whitespace-nowrap">{h.age_days < 1 ? 'today' : `${Math.round(h.age_days)}d`}</span>
                    </li>
                  ))}
                </ul>
                <div className="text-[10px] text-slate-500 mt-1.5">Live headline-materiality (fresh news only — stale decays to ~0). A signal, not a validated prediction.</div>
              </div>
            ) : news ? (
              <div className="rounded-lg bg-slate-800/60 ring-1 ring-slate-700 px-4 py-2 text-[11px] text-slate-500">
                📣 No fresh material news in the last 7 days{news.as_of ? ` (checked ${news.as_of})` : ''}.
              </div>
            ) : null}

            {d.company.summary && (
              <p className="text-sm text-slate-300 leading-relaxed max-h-40 overflow-y-auto">{d.company.summary}</p>
            )}

            <PriceChart data={d.chart} />

            <div className="grid grid-cols-3 gap-2 text-center">
              {[
                ['1M', d.stats.ret_1m], ['6M', d.stats.ret_6m], ['1Y', d.stats.ret_1y],
              ].map(([lbl, v]) => (
                <div key={lbl as string} className="rounded-lg bg-slate-800/60 py-2">
                  <div className="text-[10px] text-slate-500 uppercase">{lbl}</div>
                  <div className={'text-sm font-bold ' + pctColor(v as number)}>{v == null ? '—' : `${(v as number) >= 0 ? '+' : ''}${v}%`}</div>
                </div>
              ))}
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
              {[
                ['Price', d.stats.current != null ? `₹${d.stats.current}` : '—'],
                ['Mkt cap', fmtCr(d.company.market_cap)],
                ['52w high', d.stats.high_52w != null ? `₹${d.stats.high_52w}` : '—'],
                ['52w low', d.stats.low_52w != null ? `₹${d.stats.low_52w}` : '—'],
                ['P/E', d.fundamentals?.pe ?? '—'],
                ['ROE', d.fundamentals?.roe != null ? `${d.fundamentals.roe}%` : '—'],
                ['ROCE', d.fundamentals?.roce != null ? `${d.fundamentals.roce}%` : '—'],
                ['Pledge', d.fundamentals?.pledge != null ? `${d.fundamentals.pledge}%` : '—'],
              ].map(([lbl, v]) => (
                <div key={lbl as string} className="rounded-lg bg-slate-800/40 px-2 py-1.5">
                  <div className="text-[10px] text-slate-500 uppercase">{lbl}</div>
                  <div className="text-slate-200 font-medium tabular-nums">{v as string}</div>
                </div>
              ))}
            </div>

            {d.fundamentals && (d.fundamentals.promoter != null || d.fundamentals.fii != null) && (
              <div>
                <div className="text-[10px] text-slate-500 uppercase mb-1">Who owns it</div>
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
                  {[
                    ['Promoter', d.fundamentals.promoter, '#34d399'], ['FII', d.fundamentals.fii, '#38bdf8'],
                    ['DII', d.fundamentals.dii, '#a78bfa'], ['Public', d.fundamentals.public, '#94a3b8'],
                    ['Others', d.fundamentals.others, '#475569'],
                  ].map(([lbl, v, c]) => (
                    <span key={lbl as string} className="tabular-nums">
                      <span className="inline-block w-2 h-2 rounded-sm mr-1 align-middle" style={{ background: c as string }} />
                      {lbl as string} <b className="text-slate-200">{v == null ? '—' : `${v}%`}</b>
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div className="flex items-center justify-between pt-1">
              {safeUrl(d.company.website) ? (
                <a href={safeUrl(d.company.website)!} target="_blank" rel="noopener noreferrer" className="text-xs text-sky-400 hover:underline">{d.company.website}</a>
              ) : <span />}
              {onBuy && <button onClick={onBuy} className="text-sm font-semibold px-4 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500">Buy (paper)</button>}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

type DataInfo = {
  cache_last_date?: string
  stale?: boolean
  updating?: boolean
  message?: string
  elapsed_seconds?: number | null
  eta_seconds?: number | null
  percent?: number | null
  done?: number
  total?: number
  phase?: string        // 'reading cache' | 'downloading'
  receivedAt?: number   // client clock when this status arrived (drives the countdown)
}

function fmtDuration(sec: number) {
  const s = Math.max(0, Math.round(sec))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  return `${m}m ${String(s % 60).padStart(2, '0')}s`
}

// "Updating daily bars" with a progress bar + time remaining. The server sends an
// estimate every few seconds; between polls it counts down locally each second.
function UpdateProgress({ info }: { info: DataInfo }) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [])
  const since = info.receivedAt ? (now - info.receivedAt) / 1000 : 0
  const eta = info.eta_seconds != null ? info.eta_seconds - since : null
  const elapsed = info.elapsed_seconds != null ? info.elapsed_seconds + since : null
  const pct = info.percent ?? 0
  return (
    <span className="flex items-center gap-2 text-sky-400" title={info.message}>
      <span className="animate-pulse">●</span>
      <span>Updating daily bars</span>
      <span className="w-28 h-1.5 rounded-full bg-slate-800 overflow-hidden">
        <span className="block h-full bg-sky-500 transition-all duration-1000" style={{ width: `${pct}%` }} />
      </span>
      <span className="tabular-nums text-slate-300">{pct.toFixed(0)}%</span>
      <span className="tabular-nums text-slate-400">
        {eta == null
          ? (info.phase === 'reading cache' ? 'reading cache…' : 'estimating…')
          : eta > 1 ? `~${fmtDuration(eta)} left` : 'finishing…'}
        {elapsed != null && <span className="text-slate-600"> · {fmtDuration(elapsed)} elapsed</span>}
      </span>
    </span>
  )
}

export function Scanner() {
  const [rows, setRows] = useState<ScoreRow[]>([])
  const [count, setCount] = useState(0)
  const [liveApplied, setLiveApplied] = useState(false)
  const [descSym, setDescSym] = useState<string | null>(null)
  const [descData, setDescData] = useState<DescData | null>(null)
  const [descRow, setDescRow] = useState<ScoreRow | null>(null)
  const [descNews, setDescNews] = useState<NewsIntel | null>(null)
  const [minRating, setMinRating] = useState('')  // '' = all; else min analyst rating
  const [search, setSearch] = useState('')
  const [dataInfo, setDataInfo] = useState<DataInfo | null>(null)
  const [minPrice, setMinPrice] = useState(0)
  const [maxPrice, setMaxPrice] = useState(0)
  const [maxPe, setMaxPe] = useState(0)
  const [minInst, setMinInst] = useState(0)
  const [peLoaded, setPeLoaded] = useState(0)
  const [qtys, setQtys] = useState<Record<string, number>>({})
  const [pos, setPos] = useState<PositionsData | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [live, setLive] = useState(false)
  const [strategy, setStrategy] = useState('')
  const [scoreMode, setScoreMode] = useState('hybrid')
  const [qualityOnly, setQualityOnly] = useState(false)
  const [buyReadyOnly, setBuyReadyOnly] = useState(false)
  const [aceOnly, setAceOnly] = useState(false)
  const minPriceRef = useRef(minPrice)
  const maxPriceRef = useRef(maxPrice)
  const maxPeRef = useRef(maxPe)
  const minInstRef = useRef(minInst)
  const liveRef = useRef(live)
  const strategyRef = useRef(strategy)
  const scoreModeRef = useRef(scoreMode)
  const qualityRef = useRef(qualityOnly)
  const searchRef = useRef(search)
  minPriceRef.current = minPrice
  maxPriceRef.current = maxPrice
  maxPeRef.current = maxPe
  minInstRef.current = minInst
  liveRef.current = live
  strategyRef.current = strategy
  scoreModeRef.current = scoreMode
  qualityRef.current = qualityOnly
  searchRef.current = search

  async function loadScores() {
    const parts: string[] = []
    if (minPriceRef.current > 0) parts.push(`min_price=${minPriceRef.current}`)
    if (maxPriceRef.current > 0) parts.push(`max_price=${maxPriceRef.current}`)
    if (maxPeRef.current > 0) parts.push(`max_pe=${maxPeRef.current}`)
    if (minInstRef.current > 0) parts.push(`min_inst=${minInstRef.current}`)
    if (strategyRef.current) parts.push(`strategy=${strategyRef.current}`)
    if (scoreModeRef.current === 'hybrid') parts.push('score=hybrid')
    if (qualityRef.current) parts.push('quality=1')
    if (searchRef.current.trim()) parts.push(`q=${encodeURIComponent(searchRef.current.trim())}`)
    if (liveRef.current) parts.push('live=1')
    const q = parts.length ? '&' + parts.join('&') : ''
    const r = await api<{ count: number; rows: ScoreRow[]; pe_loaded: number; live_applied?: boolean }>(`/scanner/scores?limit=200${q}`)
    setRows(r.rows)
    setCount(r.count)
    setPeLoaded(r.pe_loaded ?? 0)
    setLiveApplied(!!r.live_applied)
    setQtys((prev) => {
      const next = { ...prev }
      for (const row of r.rows) {
        if (next[row.symbol] == null) next[row.symbol] = Math.max(1, Math.floor(10000 / row.price))
      }
      return next
    })
  }

  async function loadPositions() {
    setPos(await api<PositionsData>('/scanner/positions'))
  }

  async function loadDataInfo() {
    try { setDataInfo({ ...(await api<DataInfo>('/data/status')), receivedAt: Date.now() }) } catch { /* ignore */ }
  }

  async function refreshData() {
    setMsg('Refreshing daily bars… scores update automatically when it finishes.')
    try { await api('/data/refresh', { method: 'POST' }) } catch { /* ignore */ }
    loadDataInfo()
  }

  async function tick() {
    try {
      const m = await api<{
        closed: { symbol: string; pnl: number; score: number; reason: string }[]
        replacement: { symbol: string; score: number } | null
      }>('/scanner/manage', { method: 'POST' })
      if (m.closed.length) {
        const sold = m.closed.map((c) => `${c.symbol.replace('-EQ', '')} (${c.pnl >= 0 ? '+' : ''}${c.pnl} — ${c.reason})`).join(', ')
        const rep = m.replacement ? ` Consider rotating into ${m.replacement.symbol.replace('-EQ', '')} (score ${m.replacement.score}).` : ''
        setMsg(`Auto-sold: ${sold}.${rep}`)
      }
      await loadPositions() // leaderboard refreshes on mount/Rescan, not every tick
    } catch {
      /* transient */
    }
  }

  useEffect(() => {
    loadScores().catch(() => {})
    loadPositions().catch(() => {})
    loadDataInfo()
    const id = setInterval(tick, REFRESH_MS)
    const did = setInterval(loadDataInfo, 20000)  // poll data freshness (updates while a refresh runs)
    return () => { clearInterval(id); clearInterval(did) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // While an update runs, poll every 3s so the progress bar keeps moving; when it
  // finishes, reload scores so the fresh bars show up straight away.
  const wasUpdating = useRef(false)
  useEffect(() => {
    const updating = !!dataInfo?.updating
    if (wasUpdating.current && !updating) loadScores().catch(() => {})
    wasUpdating.current = updating
    if (!updating) return
    const id = setInterval(loadDataInfo, 3000)
    return () => clearInterval(id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dataInfo?.updating])

  // Re-apply immediately when a strategy / score mode / quality toggle changes.
  useEffect(() => {
    loadScores().catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [strategy, scoreMode, qualityOnly])

  // Debounced reload while typing in the search box.
  useEffect(() => {
    const id = setTimeout(() => { loadScores().catch(() => {}) }, 300)
    return () => clearTimeout(id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search])

  // Live mode: refresh the leaderboard with live LTP every 30s (heavier call).
  useEffect(() => {
    if (!live) return
    loadScores().catch(() => {})
    const id = setInterval(() => loadScores().catch(() => {}), 30000)
    return () => clearInterval(id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live])

  async function rescan() {
    setLoading(true)
    try {
      await Promise.all([loadScores(), loadPositions()])
    } finally {
      setLoading(false)
    }
  }

  async function buy(symbol: string, force = false) {
    const qty = qtys[symbol] || 0
    setMsg(null)
    const r = await api<{ ok: boolean; error?: string; market_blocked?: boolean }>('/scanner/buy', {
      method: 'POST',
      body: JSON.stringify({ symbol, qty, force }),
    })
    if (!r.ok && r.market_blocked) {
      // Market-regime gate tripped — let the user override the NIFTY<200EMA block.
      if (window.confirm(`${r.error}\n\nBuy ${qty} ${symbol.replace('-EQ', '')} anyway?`)) {
        return buy(symbol, true)
      }
      setMsg('Buy cancelled (market risk-off).')
      return
    }
    setMsg(r.ok ? `Bought ${qty} ${symbol.replace('-EQ', '')} (paper).` : `Rejected: ${r.error}`)
    await loadPositions()
  }

  async function openDescribe(r: ScoreRow) {
    setDescSym(r.symbol)
    setDescRow(r)
    setDescData(null)
    setDescNews(null)
    try {
      const d = await api<DescData>(`/scanner/describe?symbol=${encodeURIComponent(r.symbol)}`)
      setDescData(d)
      // Live News-Intelligence (fire-and-forget; company name sharpens relevance).
      const nm = d?.name ? `&name=${encodeURIComponent(d.name)}` : ''
      api<NewsIntel>(`/scanner/news?symbol=${encodeURIComponent(r.symbol)}${nm}`).then(setDescNews).catch(() => {})
    } catch {
      setDescData({ ok: false } as DescData)
    }
  }

  async function sell(id: number, symbol: string) {
    const r = await api<{ ok: boolean; pnl?: number }>('/scanner/sell', {
      method: 'POST',
      body: JSON.stringify({ id }),
    })
    if (r.ok) setMsg(`Sold ${symbol.replace('-EQ', '')} (paper), P&L ${money(r.pnl)}.`)
    await loadPositions()
  }

  const shown = rows.filter((r) =>
    (!minRating || (RATING_RANK[r.verdict] ?? -1) >= (RATING_RANK[minRating] ?? 99)) &&
    (!buyReadyOnly || !!r.buy_ready) &&
    (!aceOnly || (r.ace_investors != null && r.ace_investors.length > 0)))
  // Search can append unscored hits (new listings) — scale bars on scored rows only.
  const scored = rows.map((r) => r.score).filter((v): v is number => v != null)
  const max = scored.length ? Math.max(...scored) : 1
  const min = scored.length ? Math.min(...scored) : 0
  const barWidth = (s: number) => (max > min ? 22 + 76 * ((s - min) / (max - min)) : 100)

  return (
    <div className="space-y-5">
      <div className="rounded-lg bg-amber-500/10 ring-1 ring-amber-500/30 px-4 py-2 text-xs text-amber-200/90">
        <b>Paper only.</b>{' '}
        {scoreMode === 'hybrid'
          ? <>Ratings (Final score): <b className="text-emerald-300">Strong Buy ≥78</b> · <b className="text-green-300">Buy ≥64</b> · <b className="text-amber-300">Hold ≥52</b> · <span className="text-slate-300">Neutral ≥40</span> · <b className="text-rose-300">Avoid &lt;40</b>.</>
          : <>Ratings (Momentum): <b className="text-emerald-300">Strong Buy ≥125</b> · <b className="text-green-300">Buy ≥110</b> · <b className="text-amber-300">Hold ≥100</b> · <span className="text-slate-300">Neutral ≥88</span> · <b className="text-rose-300">Avoid</b>.</>}
        <b className="text-amber-400"> ★</b> = recommended (very low promoter + strong FII/DII, zero pledge).
        {scoreMode === 'hybrid' && <> Next to each ticker: <span className="text-emerald-300 font-bold">✓</span> fair entry now · <span className="text-amber-300 font-bold">▲</span> extended — open <b>ⓘ</b> for the buy price &amp; stop, or use <b>✓ Buy-ready</b> to show only good stocks at a fair entry.</>}
      </div>

      {pos && pos.market_ok === false && (
        <div className="rounded-lg bg-rose-500/10 ring-1 ring-rose-500/40 px-4 py-2 text-xs text-rose-200/90">
          <b>Market risk-off.</b> NIFTY is below its 200-day EMA — the trend regime favors caution. New buys are blocked
          by default (you can override per-trade). Existing positions still follow the exit ladder.
        </div>
      )}

      {scoreMode === 'hybrid' && (
        <div className="rounded-lg bg-slate-800/60 ring-1 ring-emerald-700/50 px-4 py-2 text-xs text-slate-300">
          <b>Final combined score (0–100)</b> — unifies every formula: Trend 20 · Momentum 15 · Quality 15 · <b>Ownership 15</b>
          (promoter / FII·DII / pledge) · Value 10 (incl. P/E≤15) · Growth 10 · Risk 10 · RS-rank 5. Scores climb as ROE/ROCE
          fundamentals finish scraping; <b>Strong Buy</b> needs full data. ★ = low-promoter + strong FII/DII + zero pledge.
        </div>
      )}

      {strategy && (
        <div className="rounded-lg bg-slate-800/60 ring-1 ring-slate-700 px-4 py-2 text-xs text-slate-400">
          Strategy {strategy} screens the ~424 stocks that have fundamental data (P/E, FII, DII, promoter).
          {strategy === 'A' && ' Its “12-month order book” condition has no data source — verify that manually from company filings.'}
        </div>
      )}

      {qualityOnly && (
        <div className="rounded-lg bg-amber-500/10 ring-1 ring-amber-500/30 px-4 py-2 text-xs text-amber-200/90">
          <b>★ Quality only:</b> ROE ≥ 15%, zero promoter pledge, and strong ownership (FII+DII ≥ 10% or promoter ≥ 50%).
          In backtests this was the <b>one screen that beat NIFTY out-of-sample</b> (with lower drawdown) — but that edge is
          partly hindsight (today's fundamentals applied to the past), so treat it as the best-justified watchlist, not a guarantee.
        </div>
      )}

      {msg && (
        <div className="rounded-lg bg-slate-800/60 ring-1 ring-slate-700 px-4 py-2.5 text-sm text-slate-300">{msg}</div>
      )}

      {/* Positions */}
      {pos && (pos.open.length > 0 || pos.closed.length > 0) && (
        <section className="rounded-xl bg-slate-900 ring-1 ring-slate-800 p-5">
          <div className="flex items-center justify-between mb-3">
            <h2 className="font-semibold">My positions (paper)</h2>
            <div className="text-sm">
              <span className="text-slate-500">Unrealized </span>
              <span className={pos.unrealized_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}>{money(pos.unrealized_pnl)}</span>
              <span className="text-slate-600"> · </span>
              <span className="text-slate-500">Realized </span>
              <span className={pos.realized_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}>{money(pos.realized_pnl)}</span>
            </div>
          </div>
          {pos.open.length > 0 ? (
            <div className="overflow-hidden rounded-lg ring-1 ring-slate-800">
              <table className="w-full text-sm">
                <thead className="bg-slate-800/60 text-slate-400 text-left">
                  <tr>
                    <th className="px-3 py-2 font-medium">Symbol</th>
                    <th className="px-3 py-2 font-medium text-right">Qty</th>
                    <th className="px-3 py-2 font-medium text-right">Entry</th>
                    <th className="px-3 py-2 font-medium text-right">Now</th>
                    <th className="px-3 py-2 font-medium text-right">Score</th>
                    <th className="px-3 py-2 font-medium text-right">P&L</th>
                    <th className="px-3 py-2 font-medium"></th>
                  </tr>
                </thead>
                <tbody>
                  {pos.open.map((p) => (
                    <tr key={p.id} className="border-t border-slate-800">
                      <td className="px-3 py-2 font-mono text-emerald-300">
                        {p.symbol.replace('-EQ', '')}
                        {p.exit_signal && (
                          <span title={p.exit_signal} className="ml-2 text-[10px] font-sans font-semibold text-rose-300 whitespace-nowrap">⚠ {p.exit_signal}</span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-right">{p.qty}</td>
                      <td className="px-3 py-2 text-right text-slate-400">{p.entry_price}</td>
                      <td className="px-3 py-2 text-right">{p.current_price}</td>
                      <td className="px-3 py-2 text-right">
                        <span className={'text-xs font-semibold px-1.5 py-0.5 rounded ring-1 ' + badge(p.verdict)}>
                          {p.current_score ?? '—'}
                        </span>
                      </td>
                      <td className={'px-3 py-2 text-right ' + (p.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400')}>{money(p.pnl)}</td>
                      <td className="px-3 py-2 text-right">
                        <button onClick={() => sell(p.id, p.symbol)} className="text-xs font-medium px-2 py-1 rounded bg-slate-700 hover:bg-slate-600">Sell</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-sm text-slate-500">No open positions.</p>
          )}
          {pos.closed.length > 0 && (
            <p className="mt-3 text-xs text-slate-500">
              Recent exits: {pos.closed.slice(0, 6).map((c) => `${c.symbol.replace('-EQ', '')} ${c.pnl >= 0 ? '+' : ''}${c.pnl}`).join(' · ')}
            </p>
          )}
        </section>
      )}

      {/* Leaderboard */}
      <section className="rounded-xl bg-slate-950 ring-1 ring-slate-800 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div>
            <h2 className="text-lg font-bold tracking-widest text-emerald-400 uppercase">
              Scanner{' '}
              {liveApplied ? (
                <span className="text-[10px] text-emerald-400 align-middle animate-pulse" title="Prices are real-time LTP from Angel">● LIVE PRICES</span>
              ) : (
                <span className="text-[10px] text-slate-500 align-middle" title="Prices are the last cached daily close — turn on the Live toggle (needs Angel connected + market open)">● PREV CLOSE</span>
              )}
            </h2>
            <p className="text-xs text-slate-500">
              {search.trim()
                ? `${shown.length} result${shown.length === 1 ? '' : 's'} for “${search.trim()}”`
                : <>{count.toLocaleString()} stocks analyzed · showing {shown.length}{minRating ? ` rated ${minRating}+` : ` of top ${rows.length}`} · P/E for {peLoaded}</>}
              {!search.trim() && maxPe > 0 && peLoaded === 0 ? ' (scrape running…)' : ''}
            </p>
            {dataInfo && (
              <p className="text-[11px] mt-0.5 flex items-center gap-1.5">
                {dataInfo.updating ? (
                  <UpdateProgress info={dataInfo} />
                ) : (
                  <>
                    <span className={dataInfo.stale ? 'text-amber-400' : 'text-slate-500'}>
                      Data as of {dataInfo.cache_last_date}{dataInfo.stale ? ' (behind)' : ' ✓'}
                    </span>
                    <button onClick={refreshData} title="Fetch the latest daily bars now"
                      className="text-slate-500 hover:text-sky-400 underline decoration-dotted">refresh</button>
                  </>
                )}
              </p>
            )}
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            <div className="relative">
              <span className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-500 text-sm pointer-events-none">🔍</span>
              <input value={search} onChange={(e) => setSearch(e.target.value)}
                placeholder="Search ticker (e.g. RELIANCE)…"
                className="w-56 rounded-lg bg-slate-800 ring-1 ring-slate-700 pl-8 pr-7 py-1.5 text-sm outline-none focus:ring-emerald-500" />
              {search && (
                <button onClick={() => setSearch('')} title="Clear search"
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-200 text-sm">✕</button>
              )}
            </div>
            <select value={scoreMode} onChange={(e) => setScoreMode(e.target.value)}
              className="rounded-lg bg-slate-800 ring-1 ring-emerald-700/60 px-2 py-1.5 text-sm font-medium outline-none focus:ring-emerald-500">
              <option value="hybrid">Score: Final (all-factor)</option>
              <option value="momentum">Score: Momentum (simple)</option>
            </select>
            <select value={minRating} onChange={(e) => setMinRating(e.target.value)}
              title="Show only stocks rated at or above this"
              className="rounded-lg bg-slate-800 ring-1 ring-slate-700 px-2 py-1.5 text-sm outline-none focus:ring-emerald-500">
              <option value="">Rating: all</option>
              <option value="Strong Buy">★ Strong Buy only</option>
              <option value="Buy">Buy &amp; above</option>
              <option value="Hold">Hold &amp; above</option>
              <option value="Neutral">Neutral &amp; above</option>
            </select>
            <button onClick={() => setQualityOnly((v) => !v)}
              title="ROE≥15 + zero pledge + strong FII/DII (or promoter≥50). The only screen that beat NIFTY out-of-sample in backtesting."
              className={'rounded-lg px-2.5 py-1.5 text-sm font-semibold ring-1 transition ' +
                (qualityOnly
                  ? 'bg-amber-500/20 text-amber-300 ring-amber-500/50'
                  : 'bg-slate-800 text-slate-400 ring-slate-700 hover:text-slate-200')}>
              ★ Quality only
            </button>
            <button onClick={() => setBuyReadyOnly((v) => !v)}
              title="Good rating AND trading at a fair entry (near trend support, not extended above it). Filters out the ones that already ran up."
              className={'rounded-lg px-2.5 py-1.5 text-sm font-semibold ring-1 transition ' +
                (buyReadyOnly
                  ? 'bg-emerald-500/20 text-emerald-300 ring-emerald-500/50'
                  : 'bg-slate-800 text-slate-400 ring-slate-700 hover:text-slate-200')}>
              ✓ Buy-ready
            </button>
            <button onClick={() => setAceOnly((v) => !v)}
              title="Held by a tracked ace/superstar investor (from quarterly ≥1% shareholding disclosures)."
              className={'rounded-lg px-2.5 py-1.5 text-sm font-semibold ring-1 transition ' +
                (aceOnly
                  ? 'bg-amber-500/20 text-amber-300 ring-amber-500/50'
                  : 'bg-slate-800 text-slate-400 ring-slate-700 hover:text-slate-200')}>
              ACE held
            </button>
            <select value={strategy} onChange={(e) => setStrategy(e.target.value)}
              className="rounded-lg bg-slate-800 ring-1 ring-slate-700 px-2 py-1.5 text-sm outline-none focus:ring-emerald-500">
              <option value="">Strategy: none</option>
              <option value="A">A · Balanced (FII&amp;DII≥10, Prom≥50, PE≤15)</option>
              <option value="B">B · High promoter (Prom≥70, PE≤15)</option>
              <option value="C">C · High institutional (FII≥30, DII≥20, PE≤15)</option>
            </select>
            <label className="text-xs text-slate-500">Price ₹</label>
            <input type="number" value={minPrice} onChange={(e) => setMinPrice(Number(e.target.value))}
              className="w-20 rounded-lg bg-slate-800 ring-1 ring-slate-700 px-2 py-1.5 text-sm outline-none focus:ring-emerald-500" />
            <span className="text-slate-600">–</span>
            <input type="number" value={maxPrice} onChange={(e) => setMaxPrice(Number(e.target.value))}
              className="w-20 rounded-lg bg-slate-800 ring-1 ring-slate-700 px-2 py-1.5 text-sm outline-none focus:ring-emerald-500" />
            <label className="text-xs text-slate-500 ml-1">Max P/E</label>
            <input type="number" value={maxPe} onChange={(e) => setMaxPe(Number(e.target.value))}
              className="w-16 rounded-lg bg-slate-800 ring-1 ring-slate-700 px-2 py-1.5 text-sm outline-none focus:ring-emerald-500" />
            <label className="text-xs text-slate-500 ml-1">FII/DII ≥</label>
            <input type="number" value={minInst} onChange={(e) => setMinInst(Number(e.target.value))}
              className="w-14 rounded-lg bg-slate-800 ring-1 ring-slate-700 px-2 py-1.5 text-sm outline-none focus:ring-emerald-500" />
            <button onClick={rescan} disabled={loading}
              className="text-sm font-medium px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50">
              {loading ? '…' : 'Rescan'}
            </button>
            <button onClick={() => setLive((v) => !v)}
              title={live && !liveApplied
                ? 'Live is ON but no feed — Angel disconnected or market closed; showing last close'
                : 'Use live intraday prices from Angel (needs connection + market open)'}
              className={'text-sm font-medium px-3 py-1.5 rounded-lg ' +
                (liveApplied ? 'bg-rose-600 hover:bg-rose-500 animate-pulse'
                  : live ? 'bg-amber-700/70 hover:bg-amber-600 ring-1 ring-amber-500/50'
                    : 'bg-slate-700 hover:bg-slate-600')}>
              {liveApplied ? '● LIVE' : live ? 'Live (no feed)' : 'Live'}
            </button>
          </div>
        </div>

        <div className="flex items-center gap-3 px-2 pb-2 text-xs uppercase tracking-widest text-slate-500">
          <div className="w-9">#</div>
          <div className="w-36">Sym</div>
          <div className="w-16 text-right">
            Price <span className={liveApplied ? 'text-emerald-400 normal-case' : 'text-slate-600 normal-case'}>{liveApplied ? '·live' : '·close'}</span>
          </div>
          <div className="w-12 text-right">P/E</div>
          <div className="w-[104px]" title="Promoter · FII · DII · Public · Others (hover a row for exact %)">Holding</div>
          <div className="w-[84px] text-center">Rating</div>
          <div className="flex-1 text-right pr-1">Score</div>
          <div className="w-[130px] text-right">Buy (paper)</div>
        </div>

        <div className="divide-y divide-slate-800/70">
          {shown.map((r) => (
            <div key={r.symbol} className={'flex items-center gap-3 px-2 py-2 ' + (r.recommended ? 'bg-amber-500/5' : '')} title={`momentum ${r.momentum_pct}% · trend ${r.trend_pct}% · quality ${r.quality}`}>
              <div className="w-9 text-slate-600 tabular-nums">#{r.rank}</div>
              <div className="w-36 font-mono font-bold text-emerald-300 flex items-center gap-1">
                {r.recommended && (
                  <span className="text-amber-400" title={`Recommended: promoter ${r.promoter}% (low) + FII ${r.fii} / DII ${r.dii} (strong institutional), pledge ${r.pledge ?? 0}%`}>★</span>
                )}
                <span className="truncate" title={r.company_name ?? undefined}>{r.symbol.replace('-EQ', '')}</span>
                {r.score == null && (
                  <span className="text-[8px] font-bold px-1 rounded bg-sky-500/25 text-sky-300 ring-1 ring-sky-500/40" title={r.unscored_reason}>NEW</span>
                )}
                {r.stale_days != null && r.stale_days > 7 && (
                  <span className="text-[8px] font-bold px-1 rounded bg-rose-500/25 text-rose-300 ring-1 ring-rose-500/40"
                    title={`Price is from ${r.last_date} — ${r.stale_days} days behind the market (suspended, illiquid, or no feed). Not buy-grade until it updates.`}>STALE</span>
                )}
                {r.price_break && (
                  <span className="text-[8px] font-bold px-1 rounded bg-orange-500/25 text-orange-300 ring-1 ring-orange-500/40"
                    title={`One-day price move beyond ±40% on ${r.price_break} that the data source never adjusted for (likely a split/bonus, or bad data). Trend, momentum and stop-loss figures for this stock are unreliable — not buy-grade.`}>DATA?</span>
                )}
                {r.exchange === 'BSE' && (
                  <span className="text-[8px] font-bold px-1 rounded bg-violet-500/30 text-violet-300 ring-1 ring-violet-500/40" title="BSE-only listing (not on NSE)">BSE</span>
                )}
                <button onClick={() => openDescribe(r)} title="Company description, ownership & price chart"
                  className="text-[11px] text-slate-500 hover:text-sky-400 leading-none">ⓘ</button>
                {r.buy_price != null && (r.in_buy_zone
                  ? <span className="text-emerald-400 text-[11px] leading-none" title={`In buy zone — buy ≤ ₹${r.buy_price} · target ₹${r.target_price} · stop ₹${r.stop_price}`}>✓</span>
                  : <span className="text-amber-400 text-[11px] leading-none" title={r.entry_action ?? ''}>▲</span>)}
                {r.ace_investors && r.ace_investors.length > 0 && (
                  <span className="text-[8px] font-bold px-1 rounded bg-amber-500/25 text-amber-300 ring-1 ring-amber-500/40"
                    title={`Ace-investor holding: ${r.ace_investors.join(', ')}`}>ACE</span>
                )}
              </div>
              <div className="w-16 text-right tabular-nums text-slate-300">{r.price ?? '—'}</div>
              <div className="w-12 text-right tabular-nums text-slate-400">{r.pe ?? '—'}</div>
              <div className="w-[104px]">
                <HoldingBar {...r} />
              </div>
              <div className="w-[84px] text-center">
                <span className={'text-[10px] font-semibold px-1.5 py-0.5 rounded ring-1 whitespace-nowrap ' + badge(r.verdict)}>{r.verdict}</span>
              </div>
              <div className="flex-1 flex items-center justify-end gap-2">
                {r.score == null ? (
                  <div className="flex-1 text-right text-[11px] text-slate-500 truncate" title={r.unscored_reason}>{r.unscored_reason}</div>
                ) : (<>
                <div className="flex-1 h-2.5 max-w-[200px] rounded-full bg-slate-800/60 overflow-hidden">
                  <div className="h-full rounded-full bg-gradient-to-r from-emerald-800 via-emerald-500 to-emerald-300 shadow-[0_0_10px_-2px] shadow-emerald-500/60"
                    style={{ width: `${barWidth(r.score)}%` }} />
                </div>
                <div className="w-14 text-right font-bold tabular-nums text-emerald-300">{r.score.toFixed(1)}</div>
                </>)}
              </div>
              <div className="w-[130px] flex items-center justify-end gap-1">
                <input type="number" value={qtys[r.symbol] ?? 1}
                  onChange={(e) => setQtys((q) => ({ ...q, [r.symbol]: Number(e.target.value) }))}
                  className="w-14 rounded bg-slate-800 ring-1 ring-slate-700 px-1.5 py-1 text-xs text-right outline-none focus:ring-emerald-500" />
                <button onClick={() => buy(r.symbol)}
                  className="text-xs font-semibold px-2.5 py-1 rounded bg-emerald-600 hover:bg-emerald-500">Buy</button>
              </div>
            </div>
          ))}
          {rows.length === 0 && !loading && (
            <div className="px-2 py-8 text-center text-sm text-slate-500">
              {search.trim() ? `No stock matches “${search.trim()}”. Search by ticker or company name (e.g. RELIANCE, Glittek Granites).` : 'No scored stocks yet — build a data cache first.'}
            </div>
          )}
          {rows.length > 0 && shown.length === 0 && (
            <div className="px-2 py-8 text-center text-sm text-slate-500">
              {aceOnly
                ? 'No matches are held by a tracked ace investor (their holdings are mostly small/mid-caps). Clear other filters, search a specific ticker, or turn off ACE held.'
                : buyReadyOnly
                  ? 'No stock is both well-rated and at a fair entry right now — the good ones are all extended above trend. Wait for a pullback, or turn off Buy-ready to see them with their target buy prices.'
                  : `None of the matches are rated ${minRating}+. Loosen the rating filter.`}
            </div>
          )}
        </div>
      </section>

      {descSym && (
        <DescriptionModal
          d={descData}
          rating={descRow?.verdict}
          score={descRow?.score ?? undefined}
          entry={descRow ?? undefined}
          news={descNews}
          loading={descData == null}
          onClose={() => { setDescSym(null); setDescData(null); setDescRow(null); setDescNews(null) }}
          onBuy={() => { const s = descSym; setDescSym(null); setDescData(null); setDescRow(null); setDescNews(null); if (s) buy(s) }}
        />
      )}
    </div>
  )
}
