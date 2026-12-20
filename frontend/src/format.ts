export const pct = (x?: number, d = 1): string =>
  x == null || Number.isNaN(x) ? '—' : `${(x * 100).toFixed(d)}%`

export const num = (x?: number): string =>
  x == null ? '—' : x.toLocaleString('en-IN')

export const money = (x?: number): string =>
  x == null || Number.isNaN(x)
    ? '—'
    : `₹${Math.round(x).toLocaleString('en-IN')}`

export const fixed = (x?: number, d = 2): string =>
  x == null || Number.isNaN(x) ? '—' : x.toFixed(d)

/** Only http(s) links from scraped/third-party data may become clickable — a
 *  `javascript:` or `data:` URL in an href would run code in our page. */
export function safeUrl(url: string | null | undefined): string | null {
  if (!url) return null
  try {
    const u = new URL(url.includes('://') ? url : `https://${url}`)
    return u.protocol === 'http:' || u.protocol === 'https:' ? u.href : null
  } catch {
    return null
  }
}
