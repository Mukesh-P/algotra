import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { AUTH_EXPIRED_EVENT, api, errorDetail } from '../api/client'

type AuthUser = { username: string; totp_enabled: boolean; mfa: boolean; recovery_codes_left: number }
type AuthState = {
  enabled: boolean
  require_2fa: boolean
  status: 'open' | 'setup' | 'login' | 'enroll' | 'ok'
  user?: AuthUser
}
type Enrollment = { secret: string; uri: string; qr_svg: string }

const AuthCtx = createContext<{ user?: AuthUser; enabled: boolean; logout: () => void }>({
  enabled: false,
  logout: () => {},
})
export const useAuth = () => useContext(AuthCtx)

/** Shows setup / sign-in / 2FA screens until the session is fully signed in. */
export function AuthGate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState | null>(null)
  const [error, setError] = useState<string | null>(null)
  // Recovery codes are shown once, after 2FA setup, before entering the app.
  const [freshCodes, setFreshCodes] = useState<string[] | null>(null)

  const refresh = useCallback(async () => {
    try {
      setState(await api<AuthState>('/auth/state'))
      setError(null)
    } catch (e) {
      setError(errorDetail(e))
    }
  }, [])

  useEffect(() => {
    refresh()
    const onExpired = () => refresh()
    window.addEventListener(AUTH_EXPIRED_EVENT, onExpired)
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, onExpired)
  }, [refresh])

  const logout = useCallback(async () => {
    await api('/auth/logout', { method: 'POST' }).catch(() => {})
    setFreshCodes(null)
    refresh()
  }, [refresh])

  if (!state) {
    return (
      <Shell>
        <p className="text-sm text-slate-400">{error ? `Can't reach the server: ${error}` : 'Loading…'}</p>
        {error && <Button onClick={refresh}>Retry</Button>}
      </Shell>
    )
  }
  if (freshCodes) {
    return <RecoveryCodes codes={freshCodes} onDone={() => { setFreshCodes(null); refresh() }} />
  }
  if (state.status === 'open' || state.status === 'ok') {
    return <AuthCtx.Provider value={{ user: state.user, enabled: state.enabled, logout }}>{children}</AuthCtx.Provider>
  }
  if (state.status === 'setup') return <Setup onDone={refresh} />
  if (state.status === 'enroll') return <Enroll user={state.user} onCodes={setFreshCodes} onCancel={logout} />
  return <Login onDone={refresh} />
}

// ── Screens ─────────────────────────────────────────────────────────

function Setup({ onDone }: { onDone: () => void }) {
  const [code, setCode] = useState('')
  const [username, setUsername] = useState('')
  const [pw, setPw] = useState('')
  const [pw2, setPw2] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (pw !== pw2) return setErr("The passwords don't match.")
    setBusy(true)
    setErr(null)
    try {
      await api('/auth/setup', {
        method: 'POST',
        body: JSON.stringify({ setup_code: code, username, password: pw }),
      })
      onDone()
    } catch (e) {
      setErr(errorDetail(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Shell title="Create your account">
      <p className="text-sm text-slate-400">
        First run. Enter the setup code from <code className="text-slate-300">backend/.auth_setup_code</code> (also
        printed in the backend log), then choose a username and password.
      </p>
      <form onSubmit={submit} className="space-y-3">
        <Field label="Setup code" value={code} onChange={setCode} autoComplete="off" autoFocus />
        <Field label="Username" value={username} onChange={setUsername} autoComplete="username" />
        <Field label="Password (10+ characters)" type="password" value={pw} onChange={setPw} autoComplete="new-password" />
        <Field label="Repeat password" type="password" value={pw2} onChange={setPw2} autoComplete="new-password" />
        <ErrorLine msg={err} />
        <Button disabled={busy || !code || !username || !pw}>{busy ? 'Creating…' : 'Create account'}</Button>
      </form>
    </Shell>
  )
}

function Login({ onDone }: { onDone: () => void }) {
  const [username, setUsername] = useState('')
  const [pw, setPw] = useState('')
  const [challenge, setChallenge] = useState<string | null>(null)
  const [code, setCode] = useState('')
  const [useRecovery, setUseRecovery] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  async function submitPassword(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setErr(null)
    try {
      const r = await api<{ step: string; challenge?: string }>('/auth/login', {
        method: 'POST',
        body: JSON.stringify({ username, password: pw }),
      })
      setPw('')
      if (r.step === 'totp' && r.challenge) setChallenge(r.challenge)
      else onDone()
    } catch (e) {
      setErr(errorDetail(e))
    } finally {
      setBusy(false)
    }
  }

  async function submitCode(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setErr(null)
    try {
      const r = await api<{ used_recovery_code: boolean; recovery_codes_left: number }>('/auth/login/totp', {
        method: 'POST',
        body: JSON.stringify({ challenge, code }),
      })
      if (r.used_recovery_code) {
        setNotice(`Recovery code used — ${r.recovery_codes_left} left.`)
        setTimeout(onDone, 2500)
      } else onDone()
    } catch (e) {
      const msg = errorDetail(e)
      setErr(msg)
      setCode('')
      if (/timed out|Too many/.test(msg)) setChallenge(null)
    } finally {
      setBusy(false)
    }
  }

  if (challenge) {
    return (
      <Shell title="Two-factor code">
        <p className="text-sm text-slate-400">
          {useRecovery
            ? 'Enter one of your saved recovery codes (each works once).'
            : 'Enter the 6-digit code from your authenticator app.'}
        </p>
        <form onSubmit={submitCode} className="space-y-3">
          <Field
            label={useRecovery ? 'Recovery code' : 'Code'}
            value={code}
            onChange={setCode}
            autoComplete="one-time-code"
            inputMode={useRecovery ? 'text' : 'numeric'}
            autoFocus
          />
          <ErrorLine msg={err} />
          {notice && <p className="text-sm text-amber-300">{notice}</p>}
          <Button disabled={busy || !code}>{busy ? 'Checking…' : 'Verify'}</Button>
        </form>
        <div className="flex justify-between text-xs">
          <button className="text-slate-400 hover:text-slate-200" onClick={() => { setUseRecovery(!useRecovery); setErr(null) }}>
            {useRecovery ? 'Use authenticator code' : 'Lost your phone? Use a recovery code'}
          </button>
          <button className="text-slate-500 hover:text-slate-300" onClick={() => { setChallenge(null); setCode('') }}>
            Back
          </button>
        </div>
      </Shell>
    )
  }

  return (
    <Shell title="Sign in">
      <form onSubmit={submitPassword} className="space-y-3">
        <Field label="Username" value={username} onChange={setUsername} autoComplete="username" autoFocus />
        <Field label="Password" type="password" value={pw} onChange={setPw} autoComplete="current-password" />
        <ErrorLine msg={err} />
        <Button disabled={busy || !username || !pw}>{busy ? 'Signing in…' : 'Sign in'}</Button>
      </form>
    </Shell>
  )
}

function Enroll({
  user,
  onCodes,
  onCancel,
}: {
  user?: AuthUser
  onCodes: (c: string[]) => void
  onCancel: () => void
}) {
  const [enr, setEnr] = useState<Enrollment | null>(null)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [showSecret, setShowSecret] = useState(false)

  useEffect(() => {
    api<Enrollment>('/auth/2fa/begin', { method: 'POST' })
      .then(setEnr)
      .catch((e) => setErr(errorDetail(e)))
  }, [])

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setErr(null)
    try {
      const r = await api<{ recovery_codes: string[] }>('/auth/2fa/confirm', {
        method: 'POST',
        body: JSON.stringify({ code }),
      })
      onCodes(r.recovery_codes)
    } catch (e) {
      setErr(errorDetail(e))
      setCode('')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Shell title="Set up two-factor authentication">
      <p className="text-sm text-slate-400">
        {user ? <>Signed in as <b className="text-slate-200">{user.username}</b>. </> : null}
        Scan this with an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password, Authy…),
        then enter the 6-digit code it shows.
      </p>
      {enr ? (
        <div className="flex flex-col items-center gap-2">
          <div className="rounded-lg bg-white p-1" dangerouslySetInnerHTML={{ __html: enr.qr_svg }} />
          <button className="text-xs text-slate-400 hover:text-slate-200" onClick={() => setShowSecret(!showSecret)}>
            {showSecret ? 'Hide key' : "Can't scan? Enter the key manually"}
          </button>
          {showSecret && (
            <code className="text-sm tracking-wider text-slate-200 break-all text-center">
              {enr.secret.match(/.{1,4}/g)?.join(' ')}
            </code>
          )}
        </div>
      ) : (
        !err && <p className="text-sm text-slate-500">Generating…</p>
      )}
      <form onSubmit={submit} className="space-y-3">
        <Field label="6-digit code" value={code} onChange={setCode} autoComplete="one-time-code" inputMode="numeric" autoFocus />
        <ErrorLine msg={err} />
        <Button disabled={busy || !enr || code.length < 6}>{busy ? 'Checking…' : 'Turn on 2FA'}</Button>
      </form>
      <button className="text-xs text-slate-500 hover:text-slate-300" onClick={onCancel}>
        Sign out
      </button>
    </Shell>
  )
}

function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const [saved, setSaved] = useState(false)
  const [copied, setCopied] = useState(false)
  const text = codes.join('\n')

  function download() {
    const url = URL.createObjectURL(new Blob([`Algotra recovery codes (each works once)\n\n${text}\n`], { type: 'text/plain' }))
    const a = Object.assign(document.createElement('a'), { href: url, download: 'algotra-recovery-codes.txt' })
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <Shell title="Save your recovery codes">
      <p className="text-sm text-slate-400">
        2FA is on. If you lose your phone, each of these codes can be used <b>once</b> instead of the 6-digit
        code. They won't be shown again — store them somewhere safe (a password manager is ideal).
      </p>
      <div className="grid grid-cols-2 gap-2 rounded-lg bg-slate-950 ring-1 ring-slate-800 p-3 font-mono text-sm text-slate-200">
        {codes.map((c) => (
          <span key={c}>{c}</span>
        ))}
      </div>
      <div className="flex gap-2">
        <button
          className="flex-1 text-sm rounded-lg px-3 py-2 bg-slate-800 hover:bg-slate-700"
          onClick={() => navigator.clipboard?.writeText(text).then(() => setCopied(true))}
        >
          {copied ? 'Copied' : 'Copy'}
        </button>
        <button className="flex-1 text-sm rounded-lg px-3 py-2 bg-slate-800 hover:bg-slate-700" onClick={download}>
          Download .txt
        </button>
      </div>
      <label className="flex items-center gap-2 text-sm text-slate-300">
        <input type="checkbox" checked={saved} onChange={(e) => setSaved(e.target.checked)} />
        I've saved these codes
      </label>
      <Button disabled={!saved} onClick={onDone}>
        Continue to Algotra
      </Button>
    </Shell>
  )
}

// ── Bits ────────────────────────────────────────────────────────────

function Shell({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex items-center justify-center px-4">
      <div className="w-full max-w-sm space-y-5 rounded-2xl bg-slate-900 ring-1 ring-slate-800 p-6">
        <div className="flex items-baseline gap-2">
          <span className="text-xl font-bold tracking-tight">Algotra</span>
          {title && <span className="text-sm text-slate-400">· {title}</span>}
        </div>
        {children}
      </div>
    </div>
  )
}

function Field({
  label,
  value,
  onChange,
  type = 'text',
  ...rest
}: {
  label: string
  value: string
  onChange: (v: string) => void
  type?: string
  autoComplete?: string
  autoFocus?: boolean
  inputMode?: 'text' | 'numeric'
}) {
  return (
    <label className="block space-y-1">
      <span className="text-xs text-slate-400">{label}</span>
      <input
        type={type}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="w-full rounded-lg bg-slate-950 ring-1 ring-slate-700 focus:ring-sky-500 outline-none px-3 py-2 text-sm"
        {...rest}
      />
    </label>
  )
}

function Button({ children, disabled, onClick }: { children: ReactNode; disabled?: boolean; onClick?: () => void }) {
  return (
    <button
      type={onClick ? 'button' : 'submit'}
      onClick={onClick}
      disabled={disabled}
      className="w-full rounded-lg px-3 py-2 text-sm font-semibold bg-sky-600 hover:bg-sky-500 disabled:opacity-40 disabled:hover:bg-sky-600"
    >
      {children}
    </button>
  )
}

function ErrorLine({ msg }: { msg: string | null }) {
  return msg ? <p className="text-sm text-rose-400">{msg}</p> : null
}
