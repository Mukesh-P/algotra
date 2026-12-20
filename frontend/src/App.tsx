import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { api } from './api/client'
import { useAuth } from './components/AuthGate'
import { Backtest } from './pages/Backtest'
import { Global } from './pages/Global'
import { Holdings } from './pages/Holdings'
import { Live } from './pages/Live'
import { PreBreakout } from './pages/PreBreakout'
import { Scanner } from './pages/Scanner'
import { TragentBoard } from './pages/TragentBoard'
import { Universe } from './pages/Universe'
import type { BrokerStatus } from './types'

type Tab = 'scanner' | 'tragent' | 'prebreakout' | 'global' | 'universe' | 'holdings' | 'backtest' | 'live'

export default function App() {
  const [tab, setTab] = useState<Tab>('scanner')
  const [status, setStatus] = useState<BrokerStatus | null>(null)
  const [connecting, setConnecting] = useState(false)
  const auth = useAuth()

  async function loadStatus() {
    try {
      setStatus(await api<BrokerStatus>('/broker/status'))
    } catch {
      /* backend not up yet */
    }
  }
  useEffect(() => {
    loadStatus()
  }, [])

  async function connect() {
    setConnecting(true)
    try {
      setStatus(await api<BrokerStatus>('/broker/connect', { method: 'POST' }))
    } catch {
      /* surfaced in panel */
    } finally {
      setConnecting(false)
    }
  }

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800 px-6 py-4 flex items-center justify-between">
        <div className="flex items-center gap-6">
          <div className="flex items-center gap-3">
            <span className="text-xl font-bold tracking-tight">Algotra</span>
            <span className="text-xs text-slate-500">NSE · BSE · US</span>
          </div>
          <nav className="flex gap-1">
            <TabButton active={tab === 'scanner'} onClick={() => setTab('scanner')}>
              Scanner
            </TabButton>
            <TabButton active={tab === 'tragent'} onClick={() => setTab('tragent')}>
              Tragent
            </TabButton>
            <TabButton active={tab === 'prebreakout'} onClick={() => setTab('prebreakout')}>
              Pre-Breakout
            </TabButton>
            <TabButton active={tab === 'global'} onClick={() => setTab('global')}>
              Global
            </TabButton>
            <TabButton active={tab === 'universe'} onClick={() => setTab('universe')}>
              Universe
            </TabButton>
            <TabButton active={tab === 'holdings'} onClick={() => setTab('holdings')}>
              Holdings
            </TabButton>
            <TabButton active={tab === 'backtest'} onClick={() => setTab('backtest')}>
              Backtest
            </TabButton>
            <TabButton active={tab === 'live'} onClick={() => setTab('live')}>
              Live
            </TabButton>
          </nav>
        </div>
        <div className="flex items-center gap-3">
        {status && (
          <span
            className={
              'text-xs font-semibold px-2.5 py-1 rounded-full ' +
              (status.paper_trading
                ? 'bg-emerald-500/15 text-emerald-400 ring-1 ring-emerald-500/30'
                : 'bg-rose-500/15 text-rose-400 ring-1 ring-rose-500/30')
            }
          >
            {status.paper_trading ? '● PAPER TRADING' : '● LIVE TRADING'}
          </span>
        )}
        {auth.user && (
          <span className="flex items-center gap-2 text-xs text-slate-400">
            <span title={auth.user.totp_enabled ? `2FA on · ${auth.user.recovery_codes_left} recovery codes left` : '2FA off'}>
              {auth.user.username}
              {auth.user.totp_enabled ? ' 🔒' : ''}
            </span>
            <button onClick={auth.logout} className="px-2 py-1 rounded-md ring-1 ring-slate-700 hover:bg-slate-800 hover:text-slate-200">
              Sign out
            </button>
          </span>
        )}
        </div>
      </header>

      <main className="max-w-5xl mx-auto px-6 py-8">
        {tab === 'scanner' ? (
          <Scanner />
        ) : tab === 'tragent' ? (
          <TragentBoard />
        ) : tab === 'prebreakout' ? (
          <PreBreakout />
        ) : tab === 'global' ? (
          <Global />
        ) : tab === 'universe' ? (
          <Universe status={status} onConnect={connect} connecting={connecting} />
        ) : tab === 'holdings' ? (
          <Holdings />
        ) : tab === 'backtest' ? (
          <Backtest />
        ) : (
          <Live />
        )}
      </main>
    </div>
  )
}

function TabButton({
  active,
  onClick,
  children,
}: {
  active: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      onClick={onClick}
      className={
        'text-sm font-medium px-3 py-1.5 rounded-lg ' +
        (active ? 'bg-slate-800 text-white' : 'text-slate-400 hover:text-slate-200')
      }
    >
      {children}
    </button>
  )
}
