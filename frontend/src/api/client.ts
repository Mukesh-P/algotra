/** Fired when the backend says the session is gone; AuthGate shows sign-in. */
export const AUTH_EXPIRED_EVENT = 'algotra:auth-expired'

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    ...init,
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      // Required by the backend on POST/PUT/PATCH/DELETE (CSRF guard).
      'X-Requested-With': 'algotra',
      ...(init?.headers ?? {}),
    },
  })
  if (!res.ok) {
    if (res.status === 401 && !path.startsWith('/auth/')) {
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT))
    }
    const text = await res.text().catch(() => '')
    throw new Error(`${res.status} ${res.statusText}${text ? ` — ${text}` : ''}`)
  }
  return (await res.json()) as T
}

/** The FastAPI `detail` message out of an api() error, for showing to people. */
export function errorDetail(e: unknown): string {
  const msg = e instanceof Error ? e.message : String(e)
  const i = msg.indexOf(' — ')
  if (i >= 0) {
    try {
      const d = JSON.parse(msg.slice(i + 3)).detail
      if (typeof d === 'string') return d
      if (Array.isArray(d) && d[0]?.msg) return d[0].msg
    } catch {
      /* not JSON */
    }
  }
  return msg
}
