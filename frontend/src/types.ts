export type BrokerStatus = {
  sdk_installed: boolean
  configured: boolean
  connected: boolean
  last_login: string | null
  profile_name: string | null
  error: string | null
  paper_trading: boolean
}

export type Summary = { total: number; nse: number; bse: number; universe: number }

export type Instrument = {
  token: string
  symbol: string
  name: string
  exchange: string
  lot_size: number
  tick_size: number
}

export type Preset = {
  key: string
  label: string
  direction: string
  side: string
  executable: boolean
}

export type DataStatus = {
  symbols: number
  candles: number
  start: string | null
  end: string | null
}

export type HoldingTrigger = {
  symbol: string
  exchange: string
  level: number
  add_qty: number
  price: number
  cash_needed: number
  add_frac: number
}

export type Holding = {
  symbol: string
  exchange: string
  qty: number
  avg_price: number
  ltp: number
  invested: number
  current_value: number
  pnl: number
  pnl_pct: number
  triggers: HoldingTrigger[]
}

export type HoldingsData = {
  connected: boolean
  message?: string
  error?: string
  cash: number | null
  holdings?: Holding[]
  recommendations?: HoldingTrigger[]
  total_cash_needed?: number
  sufficient_cash?: boolean
  shortfall?: number
}

export type ScoreRow = {
  rank: number
  symbol: string
  price: number
  // null for search hits that exist but can't be scored yet (see unscored_reason)
  score: number | null
  verdict: string
  momentum_pct: number
  trend_pct: number
  quality: number
  pe: number | null
  fii: number | null
  dii: number | null
  promoter: number | null
  public: number | null
  others: number | null
  pledge: number | null
  recommended: boolean
  exchange: string | null
  // Entry/exit discipline — "where to buy & exit" (present on the Final/hybrid score).
  buy_price?: number | null
  ideal_buy?: number | null
  target_price?: number | null
  stop_price?: number | null
  rrr?: number | null
  extended_pct?: number | null
  extension_atr?: number | null
  in_buy_zone?: boolean
  anti_chase?: boolean
  buy_ready?: boolean
  entry_action?: string | null
  // Tragent macro/sector overlay (present when the overlay is enabled).
  tragent_tilt?: number
  tragent_sector?: string | null
  tragent_stance?: string | null
  tragent_freshness?: number
  score_without_tragent?: number
  score_with_tragent?: number
  // Tragent-board enrichments
  ace_investors?: string[]
  breakout_trigger?: boolean
  pb_setup?: string | null
  pb_dist_high_pct?: number | null
  // Data-quality fields
  company_name?: string | null    // full name (search results)
  last_date?: string | null       // newest daily bar behind this price
  stale_days?: number             // how far that bar trails the market
  price_break?: string | null     // date of an unadjusted >40% one-day jump (split/bad data)
  unscored_reason?: string        // why a search hit has no score (new listing, no data yet)
  bars?: number
  listed?: string | null
  tragent_sector_source?: 'ticker' | 'industry' | null
}

export type NewsIntel = {
  nis: number
  direction: 'BULLISH' | 'BEARISH' | 'NEUTRAL'
  material_count: number
  top_headline: string | null
  top_age_days: number | null
  headlines: { title: string; age_days: number; impact: number }[]
  symbol?: string
  source?: string
  as_of?: string
}

export type TragentStatus = {
  enabled: boolean
  mode: string
  max_tilt_points: number
  max_stale_days: number
  sectors_available: number
  symbols_mapped: number
  generated_at: string | null
  overlay_age_seconds: number | null
  cutoff_date: string | null
  stale_series: string[]
  freshness_factor: number
  freshness: string
  last_error: string | null
  caveat: string
}

export type ScannerPosition = {
  id: number
  symbol: string
  qty: number
  entry_price: number
  entry_score: number
  current_price: number
  current_score: number | null
  verdict: string
  exit_signal: string | null
  pnl: number
  ret_pct: number
  entry_at: string
}

export type ScannerClosed = {
  id: number
  symbol: string
  qty: number
  entry_price: number
  exit_price: number
  pnl: number
  exit_reason: string | null
  exit_at: string | null
}

export type PositionsData = {
  open: ScannerPosition[]
  closed: ScannerClosed[]
  unrealized_pnl: number
  realized_pnl: number
  n_open: number
  market_ok: boolean
}

export type OverviewData = {
  broker: BrokerStatus
  universe: Summary
  data: DataStatus
  paper: null | {
    as_of_date: string | null
    starting_capital: number
    equity: number
    total_return: number
    realized_pnl: number
    unrealized_pnl: number
    n_open: number
    n_pending: number
    n_trades: number
    win_rate: number
    equity_curve: { date: string; equity: number }[]
  }
  live: LiveStatus
  orders: OrderLogEntry[]
}

export type LiveStatus = {
  paper_trading: boolean
  connected: boolean
  armed: boolean
  armed_seconds_left: number
  can_arm: boolean
  live_ready: boolean
  guardrails: {
    max_order_value: number
    max_orders_per_day: number
    allowed_exchanges: string[]
  }
  error?: string
}

export type OrderSuggestion = {
  symbol: string
  token: string
  exchange: string
  last_close: number
  trailing_return: number
  suggested_qty: number
  as_of: string
}

export type OrderLogEntry = {
  id: number
  ts: string
  mode: string
  symbol: string
  exchange: string
  side: string
  qty: number
  order_type: string
  price: number
  status: string
  broker_order_id: string | null
  message: string | null
}

export type PaperState = {
  initialized: boolean
  as_of_date?: string | null
  config?: {
    lookback: number
    threshold: number
    holding_days: number
    max_positions: number
    slippage_pct: number
  }
  starting_capital?: number
  cash?: number
  holdings_value?: number
  equity?: number
  total_return?: number
  unrealized_pnl?: number
  realized_pnl?: number
  n_open?: number
  n_pending?: number
  n_trades?: number
  win_rate?: number
  positions?: {
    symbol: string
    qty: number
    entry_price: number
    entry_date: string
    planned_exit_date: string
    last_price: number
    unrealized_pnl: number
  }[]
  pending?: { symbol: string; signal_date: string }[]
  trades?: {
    symbol: string
    entry_date: string
    exit_date: string
    qty: number
    net_pnl: number
    ret_net: number
  }[]
  equity_curve?: { date: string; equity: number }[]
}

export type BacktestResult = {
  note?: string
  error?: string
  params?: Record<string, unknown>
  summary: null | {
    n_trades: number
    win_rate: number
    avg_gross_ret: number
    avg_net_ret: number
    median_net_ret: number
    profit_factor: number
    avg_cost_bps: number
    gross_total_pnl: number
    total_costs: number
    net_total_pnl: number
  }
  portfolio?: {
    start_date: string
    end_date: string
    start_equity: number
    end_equity: number
    total_return: number
    cagr: number
    max_drawdown: number
    sharpe: number
  }
  verdict?: { survives_costs: boolean; executable: boolean; note: string }
  equity_curve?: { date: string; equity: number }[]
  trades_sample?: {
    symbol: string
    entry_date: string
    exit_date: string
    ret_net: number
    net_pnl: number
  }[]
}
