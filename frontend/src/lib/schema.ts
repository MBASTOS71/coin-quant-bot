/**
 * Espelho TypeScript de engine/schemas.py (SCHEMA_VERSION 1.0.0) e do
 * envelope descrito em docs/ws-protocol.md. Tipos "de fio" (wire).
 * O dashboard converte isto para o modelo interno em lib/adapter.ts.
 */
export const SCHEMA_VERSION = '1.0.0'

export type Side = 'BUY' | 'SELL'
export type OrderType = 'MARKET' | 'LIMIT' | 'LIMIT_MAKER'
export type OrderStatus = 'NEW' | 'QUEUED' | 'PARTIALLY_FILLED' | 'FILLED' | 'CANCELED' | 'REJECTED'
export type TradeMode = 'PAPER' | 'LIVE'
export type Action = 'BUY' | 'SELL' | 'HOLD' | 'HEDGE' | 'FLATTEN' | 'BLOCKED'
export type FeedEventKind = 'BUY' | 'SELL' | 'SETTLED' | 'HEDGED'

export interface PriceLevel { price: number; qty: number }
export interface OrderBookL2 { symbol: string; ts: number; bids: PriceLevel[]; asks: PriceLevel[]; last_update_id?: number | null }
export interface Trade { symbol: string; ts: number; price: number; qty: number; side: Side; trade_id?: number | null }
export interface Tick {
  symbol: string; ts: number; bid: number; ask: number; bid_qty: number; ask_qty: number
  last: number; mid: number; microprice: number; volume_24h?: number | null
}
export interface KalmanState {
  symbol: string; ts: number; observed: number; fair: number; variance: number; gain: number
  innovation: number; innovation_std: number; trend?: number | null
}
export interface Signal {
  symbol: string; ts: number; fair_price: number; best_bid: number; best_ask: number
  edge_buy_bps: number; edge_sell_bps: number
  /** custo round-trip: 2*fee_taker + slippage esperado */ cost_bps: number; threshold_bps: number
  vwap?: number | null; inventory_skew_bps?: number; action?: Action; confidence?: number
}
export interface Order {
  id: string; client_id?: string | null; symbol: string; ts: number; side: Side; type: OrderType
  qty: number; price?: number | null; notional_usd: number; status?: OrderStatus; mode?: TradeMode
  signal_ts?: number | null; reason?: string | null
}
export interface Fill {
  order_id: string; symbol: string; ts: number; side: Side; price: number; qty: number
  notional_usd: number; fee_usd: number; fee_asset?: string; slippage_bps?: number
  latency_ms?: number | null; is_maker?: boolean; mode?: TradeMode; kind?: FeedEventKind
  realized_pnl_usd?: number | null
}
export interface Position {
  symbol: string; ts: number; qty: number; avg_price: number; mark_price: number; notional_usd: number
  unrealized_pnl_usd: number; realized_pnl_usd: number; exposure_pct: number
}
export interface Portfolio {
  ts: number; mode: TradeMode; cash_usd: number; equity_usd: number; starting_equity_usd: number
  day_start_equity_usd: number; realized_pnl_usd: number; unrealized_pnl_usd: number; positions: Position[]
  matched_inventory_pct?: number; position_imbalance_pct?: number; trades_count?: number; win_rate?: number
  avg_trade_pnl_usd?: number; median_trade_pnl_usd?: number; trades_per_hour?: number
}
export interface RiskState {
  ts: number; dry_run: boolean; mode: TradeMode; kill_switch: boolean; kill_reason?: string | null
  daily_pnl_pct: number; max_daily_loss_pct: number; max_position_pct: number; max_slippage_bps: number
  edge_cost_multiplier: number; min_notional_usd: number; hedge_enabled: boolean
  session_filter_active?: boolean; open_exposure_pct?: Record<string, number>; breaches?: string[]
}
export interface RuleCheck { rule: string; passed: boolean; value?: number | null; limit?: number | null }
export interface DecisionTraceEntry {
  id: string; ts: number; symbol: string; action: Action; message: string
  fair_price?: number | null; best_bid?: number | null; best_ask?: number | null; edge_bps?: number | null
  threshold_bps?: number | null; inventory_qty?: number | null; checks?: RuleCheck[]; order_id?: string | null
}
/** config = Settings.public_dict() (engine/config.py). Todos opcionais por robustez. */
export interface PublicConfig {
  dry_run?: boolean; live_trading?: boolean; exchange?: string; market_type?: string; symbols?: string[]
  data_source?: string; paper_starting_capital?: number; compounding?: boolean; max_position_pct?: number
  max_daily_loss_pct?: number; max_slippage_bps?: number; edge_cost_multiplier?: number; min_notional_usd?: number
  taker_fee_bps?: number; maker_fee_bps?: number; hedge_enabled?: boolean; session_filter_enabled?: boolean
  session_hours_utc?: string; ws_max_hz?: number; mode?: TradeMode
  [k: string]: unknown
}
export interface Hello { server: string; schema: string; mode: TradeMode; dry_run: boolean; symbols: string[]; config: PublicConfig }

/** Tópico aditivo `analytics` (PR #3, engine/strategy/continuous.py::analytics). Campos opcionais. */
export interface Analytics {
  performance?: { trades?: number; fills?: number; pnl_total?: number; pnl_mean?: number; pnl_median?: number; win_rate_pct?: number
    trades_per_hour?: number; avg_win?: number; avg_loss?: number; profit_factor?: number | null }
  bowtie?: { points: { x: number; y: number; symbol: string; side: string }[]; bins: { x_mid: number; n: number; p10: number; p50: number; p90: number }[]; asymmetry: number | null }
  kalman?: Record<string, { acf?: number[]; fair_forecast?: number; slope_bps_s?: number; fair_std_bps?: number; q_scale?: number; vwap?: number | null }>
  fill_vwap?: { buy?: number | null; sell?: number | null }
  fees_paid_usd?: number
  daily_kill?: boolean
  hedge?: { enabled: boolean; action: string; target_notional: number; betas: Record<string, number>; reason: string }
  decision_counts?: Record<string, number>
}

export type WsTopic = 'analytics' | 'hello' | 'tick' | 'book' | 'trade' | 'kalman' | 'signal' | 'order' | 'fill' | 'portfolio' | 'risk' | 'trace' | 'heartbeat' | 'error'

interface Env<T extends WsTopic, D> { v: string; topic: T; ts: number; symbol?: string | null; data: D }
export type WsEnvelope =
  | Env<'hello', Hello> | Env<'tick', Tick> | Env<'book', OrderBookL2> | Env<'trade', Trade>
  | Env<'kalman', KalmanState> | Env<'signal', Signal> | Env<'order', Order> | Env<'fill', Fill>
  | Env<'portfolio', Portfolio> | Env<'risk', RiskState> | Env<'trace', DecisionTraceEntry>
  | Env<'analytics', Analytics> | Env<'heartbeat', { seq: number }> | Env<'error', { code: string; message: string }>

export function env<E extends WsEnvelope>(topic: E['topic'], data: E['data'], ts: number, symbol: string | null = null): E {
  return { v: SCHEMA_VERSION, topic, ts, symbol, data } as E
}
