export function EquityCurve({
  points,
  baseline,
}: {
  points: { date: string; equity: number }[]
  baseline?: number
}) {
  if (!points || points.length < 2) return null
  const w = 800
  const h = 200
  const pad = 10
  const eq = points.map((p) => p.equity)
  const lo = Math.min(...eq, baseline ?? Infinity)
  const hi = Math.max(...eq, baseline ?? -Infinity)
  const rng = hi - lo || 1

  const x = (i: number) => pad + (i / (points.length - 1)) * (w - 2 * pad)
  const y = (v: number) => h - pad - ((v - lo) / rng) * (h - 2 * pad)

  const path = points
    .map((p, i) => `${i === 0 ? 'M' : 'L'}${x(i).toFixed(1)},${y(p.equity).toFixed(1)}`)
    .join(' ')

  const up = eq[eq.length - 1] >= (baseline ?? eq[0])
  const stroke = up ? '#34d399' : '#fb7185'

  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="w-full h-48" preserveAspectRatio="none">
      {baseline != null && (
        <line
          x1={pad}
          x2={w - pad}
          y1={y(baseline)}
          y2={y(baseline)}
          stroke="#475569"
          strokeDasharray="4 4"
          strokeWidth={1}
        />
      )}
      <path d={`${path} L${x(points.length - 1)},${h - pad} L${pad},${h - pad} Z`} fill={stroke} opacity={0.08} />
      <path d={path} fill="none" stroke={stroke} strokeWidth={1.5} />
    </svg>
  )
}
