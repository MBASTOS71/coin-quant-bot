/**
 * Simulador de mercado + paper broker para rodar o dashboard sem backend.
 * Emite envelopes no contrato oficial (docs/ws-protocol.md, schemas 1.0.0).
 * Tudo aqui é SINTÉTICO: preços partem de sementes plausíveis e seguem
 * passeio aleatório com ruído de microestrutura mean-reverting.
 * Sem dependência de DOM: roda no navegador e no Node (mock/server.ts).
 */
import {
  env, type Action, type Analytics, type DecisionTraceEntry, type Fill, type Hello, type KalmanState, type OrderBookL2,
  type Portfolio, type Position, type RiskState, type RuleCheck, type Signal, type Tick, type WsEnvelope,
} from '../lib/schema'

interface SymCfg { seed: number; vol: number; noise: number; tick: number; spreadBps: number; depthQty: number }

const SYMS: Record<string, SymCfg> = {
  'BTC/USDT': { seed: 96000, vol: 1.0, noise: 7, tick: 0.01, spreadBps: 0.6, depthQty: 0.35 },
  'ETH/USDT': { seed: 3400, vol: 1.5, noise: 10, tick: 0.01, spreadBps: 1.0, depthQty: 6 },
  'SOL/USDT': { seed: 190, vol: 3.0, noise: 16, tick: 0.01, spreadBps: 1.6, depthQty: 120 },
  'SUI/USDT': { seed: 3.9, vol: 4.2, noise: 22, tick: 0.0001, spreadBps: 2.5, depthQty: 5000 },
}

const FEE_BPS = 10
const SLIP_EST_BPS = 2
const EDGE_MULT = 2
const MAX_POS_PCT = 0.2
const DAILY_LOSS_PCT = 0.03
const MAX_SLIP_BPS = 10
const MIN_NOTIONAL = 10
const CAPITAL0 = 100

function randn() {
  let u = 0, v = 0
  while (u === 0) u = Math.random()
  while (v === 0) v = Math.random()
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v)
}
const round = (x: number, tick: number) => Math.round(x / tick) * tick
const fmt = (x: number) => (x >= 100 ? x.toFixed(2) : x >= 1 ? x.toFixed(3) : x.toFixed(5))
const sh = (s: string) => s.split('/')[0]

interface SymState {
  cfg: SymCfg
  value: number // valor latente
  dev: number // desvio de microestrutura (bps), AR(1)
  x: number; P: number; Q: number; R: number // Kalman local-level
  qty: number; avg: number; mark: number; realized: number
  openedAt: number; lastTrade: number; entryMid: number
  innov: number[]
  pv: number; v: number // VWAP exponencial
}

export class MockEngine {
  private s: Record<string, SymState> = {}
  private cash = CAPITAL0
  private dayStart = CAPITAL0
  private realized: number[] = []
  private boughtCost = 0
  private soldCost = 0
  private kill = false
  private killReason: string | null = null
  private seq = 1
  private hb = 0
  private t0 = 0
  private lastPf = 0
  private closed: { symbol: string; x: number; y: number; pnl: number }[] = []
  private counts: Record<string, number> = {}
  private fees = 0

  constructor() {
    for (const [sym, cfg] of Object.entries(SYMS)) {
      const p = cfg.seed
      this.s[sym] = {
        cfg, value: p, dev: 0, x: p, P: (p * 1e-4) ** 2,
        Q: (p * cfg.vol * 1e-4) ** 2 * 0.25, R: (p * cfg.noise * 1e-4) ** 2,
        qty: 0, avg: 0, mark: p, realized: 0, openedAt: 0, lastTrade: 0, entryMid: p, innov: [], pv: 0, v: 0,
      }
    }
  }

  hello(now = Date.now()): WsEnvelope {
    const data: Hello = {
      server: 'mock-ws (frontend/mock)', schema: '1.0.0', mode: 'PAPER', dry_run: true, symbols: Object.keys(SYMS),
      config: {
        dry_run: true, live_trading: false, exchange: 'binance', market_type: 'spot', symbols: Object.keys(SYMS),
        data_source: 'mock', paper_starting_capital: CAPITAL0, compounding: true, max_position_pct: MAX_POS_PCT,
        max_daily_loss_pct: DAILY_LOSS_PCT, max_slippage_bps: MAX_SLIP_BPS, edge_cost_multiplier: EDGE_MULT,
        min_notional_usd: MIN_NOTIONAL, taker_fee_bps: FEE_BPS, maker_fee_bps: FEE_BPS, hedge_enabled: false,
        session_filter_enabled: false, session_hours_utc: '07-11,13-17', ws_max_hz: 4, mode: 'PAPER',
      },
    }
    return env('hello', data, now)
  }

  setKill(on: boolean, reason = 'manual') {
    this.kill = on
    this.killReason = on ? reason : null
  }

  /** Um passo de simulação (~250 ms). */
  step(now = Date.now()): WsEnvelope[] {
    if (!this.t0) this.t0 = now
    const out: WsEnvelope[] = []
    const market = randn() // fator comum (cripto anda junto)
    for (const [sym, st] of Object.entries(this.s)) {
      const c = st.cfg
      const jump = Math.random() < 0.004 ? randn() * c.vol * 6 : 0
      st.value *= 1 + ((0.75 * market + 0.66 * randn()) * c.vol * 0.5 + jump) * 1e-4
      const shock = Math.random() < 0.03 ? Math.max(-3, Math.min(3, randn())) * c.noise * 4 : 0
      st.dev = 0.9 * st.dev + randn() * c.noise * 0.45 + shock
      const mid = st.value * (1 + st.dev * 1e-4)
      const half = (mid * c.spreadBps * 1e-4) / 2
      const bid = round(mid - half, c.tick)
      const ask = round(mid + half, c.tick)
      const bidQty = c.depthQty * (0.2 + Math.random())
      const askQty = c.depthQty * (0.2 + Math.random())
      const micro = (ask * bidQty + bid * askQty) / (bidQty + askQty)
      st.mark = bid

      const tick: Tick = { symbol: sym, ts: now, bid, ask, bid_qty: bidQty, ask_qty: askQty, last: Math.random() < 0.5 ? bid : ask, mid, microprice: micro }
      out.push(env('tick', tick, now, sym))

      // Kalman local-level sobre o microprice
      const xPrior = st.x
      const pPrior = st.P + st.Q
      const S = pPrior + st.R
      const K = pPrior / S
      const innov = micro - xPrior
      st.x = xPrior + K * innov
      st.P = (1 - K) * pPrior
      st.innov.push(innov / Math.sqrt(S)); if (st.innov.length > 400) st.innov.shift()
      const kal: KalmanState = { symbol: sym, ts: now, observed: micro, fair: st.x, variance: st.P, gain: K, innovation: innov, innovation_std: innov / Math.sqrt(S) }

      const w = c.depthQty * 0.01 * (1 + Math.random())
      st.v = st.v * 0.995 + w
      st.pv = st.pv * 0.995 + mid * w
      const cost = 2 * FEE_BPS + SLIP_EST_BPS // round-trip (entrada + saída), como em schemas.Signal.cost_bps
      const sig: Signal = {
        symbol: sym, ts: now, fair_price: st.x, best_bid: bid, best_ask: ask,
        edge_buy_bps: ((st.x - ask) / ask) * 1e4, edge_sell_bps: ((bid - st.x) / bid) * 1e4,
        cost_bps: cost, threshold_bps: EDGE_MULT * cost, vwap: st.pv / st.v, inventory_skew_bps: 0, action: 'HOLD', confidence: 0,
      }
      out.push(env('signal', sig, now, sym))
      out.push(env('kalman', kal, now, sym))
      if (Math.random() < 0.5) out.push(env('book', this.book(sym, bid, ask, now), now, sym))

      this.decide(sym, st, sig, now, out)
    }

    const pf = this.portfolio(now)
    if (!this.kill && (pf.equity_usd - this.dayStart) / this.dayStart <= -DAILY_LOSS_PCT) {
      this.setKill(true, `perda diária >= ${DAILY_LOSS_PCT * 100}%`)
    }
    if (now - this.lastPf >= 1000) {
      this.lastPf = now
      out.push(env('portfolio', pf, now))
      out.push(env('risk', this.risk(pf, now), now))
      out.push(env('analytics', this.analytics(pf), now))
      out.push(env('heartbeat', { seq: this.hb++ }, now))
    }
    return out
  }

  private decide(sym: string, st: SymState, g: Signal, now: number, out: WsEnvelope[]) {
    const s = sh(sym)
    const equity = this.equity()
    const cap = equity * MAX_POS_PCT
    const cooldown = now - st.lastTrade < 2500

    if (st.qty === 0 && g.edge_buy_bps >= g.threshold_bps && !cooldown) {
      const notional = Math.min(cap, this.cash * 0.98)
      const slip = Math.abs(randn()) * 1.8
      const checks: RuleCheck[] = [
        { rule: 'edge>=2x_cost', passed: true, value: g.edge_buy_bps, limit: g.threshold_bps },
        { rule: 'kill_switch', passed: !this.kill },
        { rule: 'min_notional', passed: notional >= MIN_NOTIONAL, value: notional, limit: MIN_NOTIONAL },
        { rule: 'max_position_pct', passed: notional <= cap + 1e-9, value: notional / equity, limit: MAX_POS_PCT },
        { rule: 'max_slippage_bps', passed: slip <= MAX_SLIP_BPS, value: slip, limit: MAX_SLIP_BPS },
      ]
      if (checks.some((c) => !c.passed)) {
        if (Math.random() < 0.3) out.push(this.trace(now, sym, 'BLOCKED', `${s} edge +${g.edge_buy_bps.toFixed(1)}bps bloqueado`, g, st, checks))
        return
      }
      const px = g.best_ask * (1 + slip * 1e-4)
      const qty = notional / px
      const fee = notional * FEE_BPS * 1e-4
      this.cash -= notional + fee
      st.qty = qty
      st.avg = px * (1 + FEE_BPS * 1e-4)
      st.openedAt = now
      st.lastTrade = now
      st.entryMid = (g.best_bid + g.best_ask) / 2
      this.boughtCost += notional
      this.fees += fee
      const oid = this.oid()
      out.push(this.trace(now, sym, 'BUY', `${s} fair ${fmt(g.fair_price)} > ask ${fmt(g.best_ask)} edge +${g.edge_buy_bps.toFixed(1)}bps >= ${g.threshold_bps.toFixed(0)}bps · size ${notional.toFixed(2)} USDT (${((notional / equity) * 100).toFixed(1)}% eq)`, g, st, checks, oid))
      out.push(env('order', { id: oid, symbol: sym, ts: now, side: 'BUY', type: 'MARKET', qty, notional_usd: notional, status: 'FILLED', mode: 'PAPER', signal_ts: now, reason: 'edge' }, now, sym))
      out.push(env('fill', this.fill(oid, now, sym, 'BUY', 'BUY', px, qty, fee, slip), now, sym))
      return
    }

    if (st.qty > 0) {
      const target = st.avg * (1 + (FEE_BPS + 4) * 1e-4)
      const stop = st.avg * (1 - 0.006)
      const reverted = g.edge_sell_bps >= -2 && g.best_bid >= target
      const stopped = g.best_bid <= stop
      const stale = now - st.openedAt > 90_000 && g.best_bid >= st.avg * (1 - 0.001)
      if (reverted || stopped || stale) {
        const slip = Math.abs(randn()) * 1.5
        const px = g.best_bid * (1 - slip * 1e-4)
        const qty = st.qty
        const notional = px * qty
        const fee = notional * FEE_BPS * 1e-4
        const pnl = notional - fee - qty * st.avg
        this.cash += notional - fee
        this.realized.push(pnl)
        this.soldCost += qty * st.avg
        st.realized += pnl
        this.fees += fee
        const mid = (g.best_bid + g.best_ask) / 2
        this.closed.push({ symbol: sym, x: ((mid - st.entryMid) / st.entryMid) * 1e4, y: (pnl / (qty * st.avg)) * 1e4, pnl })
        if (this.closed.length > 500) this.closed.shift()
        const hold = (now - st.openedAt) / 1000
        const why = stopped ? 'stop -60bps' : stale ? 'timeout 90s' : 'reversão ao fair'
        const oid = this.oid()
        out.push(this.trace(now, sym, stopped ? 'FLATTEN' : 'SELL', `${s} saída (${why}) bid ${fmt(g.best_bid)} vs avg ${fmt(st.avg)} · ${pnl >= 0 ? '+' : ''}${pnl.toFixed(4)} USDT em ${hold.toFixed(0)}s`, g, st, [], oid))
        out.push(env('order', { id: oid, symbol: sym, ts: now, side: 'SELL', type: 'MARKET', qty, notional_usd: notional, status: 'FILLED', mode: 'PAPER', reason: why }, now, sym))
        out.push(env('fill', this.fill(oid, now, sym, 'SELL', 'SELL', px, qty, fee, slip), now, sym))
        out.push(env('fill', this.fill(oid, now + 1, sym, 'SELL', 'SETTLED', px, qty, 0, 0, pnl), now + 1, sym))
        st.qty = 0
        st.avg = 0
        st.lastTrade = now
        return
      }
    }

    if (Math.random() < 0.01) {
      out.push(this.trace(now, sym, 'HOLD', `${s} edge ${g.edge_buy_bps.toFixed(1)}bps < ${g.threshold_bps.toFixed(0)}bps, aguardando`, g, st, [{ rule: 'edge>=2x_cost', passed: false, value: g.edge_buy_bps, limit: g.threshold_bps }]))
    }
  }

  private oid() { return `P-${String(this.seq++).padStart(6, '0')}` }

  private trace(ts: number, symbol: string, action: Action, message: string, g: Signal, st: SymState, checks: RuleCheck[], order_id?: string): WsEnvelope {
    this.counts[action] = (this.counts[action] ?? 0) + 1
    const d: DecisionTraceEntry = {
      id: `T-${ts}-${this.seq++}`, ts, symbol, action, message, fair_price: g.fair_price, best_bid: g.best_bid, best_ask: g.best_ask,
      edge_bps: action === 'SELL' || action === 'FLATTEN' ? g.edge_sell_bps : g.edge_buy_bps, threshold_bps: g.threshold_bps,
      inventory_qty: st.qty, checks, order_id: order_id ?? null,
    }
    return env('trace', d, ts, symbol)
  }

  private fill(order_id: string, ts: number, symbol: string, side: 'BUY' | 'SELL', kind: Fill['kind'], price: number, qty: number, fee: number, slip: number, pnl?: number): Fill {
    return {
      order_id, symbol, ts, side, price, qty, notional_usd: price * qty, fee_usd: fee, fee_asset: 'USDT',
      slippage_bps: slip, latency_ms: Math.round(15 + Math.random() * 60), is_maker: false, mode: 'PAPER', kind,
      realized_pnl_usd: pnl ?? null,
    }
  }

  private book(symbol: string, bid: number, ask: number, ts: number): OrderBookL2 {
    const c = this.s[symbol].cfg
    const lvl = (start: number, dir: 1 | -1) => {
      const arr = []
      for (let i = 0; i < 20; i++) {
        const price = round(start * (1 + dir * i * 0.8 * 1e-4) + dir * i * c.tick, c.tick)
        const qty = c.depthQty * (0.2 + Math.random() * 1.2) * (1 + i * 0.08) * (Math.random() < 0.05 ? 4 : 1)
        arr.push({ price, qty })
      }
      return arr
    }
    return { symbol, ts, bids: lvl(bid, -1), asks: lvl(ask, 1) }
  }

  private equity() {
    let inv = 0
    for (const st of Object.values(this.s)) inv += st.qty * st.mark
    return this.cash + inv
  }

  private portfolio(now: number): Portfolio {
    const equity = this.equity()
    const positions: Position[] = Object.entries(this.s).map(([symbol, st]) => ({
      symbol, ts: now, qty: st.qty, avg_price: st.avg, mark_price: st.mark, notional_usd: st.qty * st.mark,
      unrealized_pnl_usd: st.qty * (st.mark - st.avg), realized_pnl_usd: st.realized, exposure_pct: equity ? (st.qty * st.mark) / equity : 0,
    }))
    const ex = positions.map((p) => p.notional_usd)
    const totEx = ex.reduce((a, b) => a + b, 0)
    const imbalance = totEx > 0 && ex.length > 1 ? (Math.max(...ex) - Math.min(...ex)) / totEx : 0
    const r = this.realized
    const sorted = [...r].sort((a, b) => a - b)
    const hrs = Math.max((now - this.t0) / 3.6e6, 1 / 60)
    const realized = r.reduce((a, b) => a + b, 0)
    return {
      ts: now, mode: 'PAPER', cash_usd: this.cash, equity_usd: equity, starting_equity_usd: CAPITAL0, day_start_equity_usd: this.dayStart,
      realized_pnl_usd: realized, unrealized_pnl_usd: positions.reduce((a, p) => a + p.unrealized_pnl_usd, 0), positions,
      // frações 0..1, mesmas definições de engine/execution/portfolio.py
      matched_inventory_pct: this.boughtCost ? Math.min(1, this.soldCost / this.boughtCost) : 0,
      position_imbalance_pct: imbalance,
      trades_count: r.length, win_rate: r.length ? r.filter((x) => x > 0).length / r.length : 0,
      avg_trade_pnl_usd: r.length ? realized / r.length : 0, median_trade_pnl_usd: sorted.length ? sorted[sorted.length >> 1] : 0,
      trades_per_hour: r.length / hrs,
    }
  }

  /** Mesmo formato de engine/strategy/continuous.py::analytics (PR #3). */
  private analytics(pf: Portfolio): Analytics {
    const pts = this.closed.map((t) => ({ x: t.x, y: t.y, symbol: t.symbol, side: 'LONG' }))
    const bins: NonNullable<Analytics['bowtie']>['bins'] = []
    if (pts.length) {
      const xs = pts.map((p) => p.x)
      let lo = Math.min(...xs), hi = Math.max(...xs)
      if (hi - lo < 1e-9) hi = lo + 1
      const nb = 11, w = (hi - lo) / nb
      for (let i = 0; i < nb; i++) {
        const a = lo + i * w, b = a + w
        const ys = pts.filter((p) => (p.x >= a && p.x < b) || (i === nb - 1 && p.x === hi)).map((p) => p.y).sort((m, n) => m - n)
        if (!ys.length) continue
        const q = (f: number) => ys[Math.min(ys.length - 1, Math.round(f * (ys.length - 1)))]
        bins.push({ x_mid: (a + b) / 2, n: ys.length, p10: q(0.1), p50: q(0.5), p90: q(0.9) })
      }
    }
    const mean = (a: number[]) => (a.length ? a.reduce((x, y) => x + y, 0) / a.length : 0)
    const up = pts.filter((p) => p.x > 0).map((p) => p.y), dn = pts.filter((p) => p.x <= 0).map((p) => p.y)
    const pnls = this.closed.map((t) => t.pnl)
    const wins = pnls.filter((p) => p > 0), losses = pnls.filter((p) => p <= 0)
    const kalman: NonNullable<Analytics['kalman']> = {}
    for (const [sym, st] of Object.entries(this.s)) {
      const z = st.innov, m = mean(z), d = z.map((v) => v - m), c0 = d.reduce((a, b) => a + b * b, 0) || 1
      const acf = Array.from({ length: 20 }, (_, k) => { let sum = 0; for (let i = k + 1; i < d.length; i++) sum += d[i] * d[i - k - 1]; return sum / c0 })
      kalman[sym] = { acf, fair_forecast: st.x, slope_bps_s: 0, fair_std_bps: (Math.sqrt(st.P) / st.x) * 1e4, q_scale: 1, vwap: st.v ? st.pv / st.v : null }
    }
    return {
      performance: { trades: pnls.length, pnl_total: pnls.reduce((a, b) => a + b, 0), pnl_mean: pf.avg_trade_pnl_usd, pnl_median: pf.median_trade_pnl_usd,
        win_rate_pct: (pf.win_rate ?? 0) * 100, trades_per_hour: pf.trades_per_hour, avg_win: mean(wins), avg_loss: mean(losses),
        profit_factor: losses.length && losses.reduce((a, b) => a + b, 0) < 0 ? wins.reduce((a, b) => a + b, 0) / -losses.reduce((a, b) => a + b, 0) : null },
      bowtie: { points: pts, bins, asymmetry: pts.length ? mean(up) + mean(dn) : null },
      kalman, fees_paid_usd: this.fees, daily_kill: this.kill,
      hedge: { enabled: false, action: 'DISABLED', target_notional: 0, betas: {}, reason: 'HEDGE_ENABLED=false (spot sem alavancagem)' },
      decision_counts: { ...this.counts },
    }
  }

  private risk(pf: Portfolio, now: number): RiskState {
    const open_exposure_pct: Record<string, number> = {}
    for (const p of pf.positions) open_exposure_pct[p.symbol] = p.exposure_pct
    return {
      ts: now, dry_run: true, mode: 'PAPER', kill_switch: this.kill, kill_reason: this.killReason,
      daily_pnl_pct: (pf.equity_usd - this.dayStart) / this.dayStart, max_daily_loss_pct: DAILY_LOSS_PCT,
      max_position_pct: MAX_POS_PCT, max_slippage_bps: MAX_SLIP_BPS, edge_cost_multiplier: EDGE_MULT,
      min_notional_usd: MIN_NOTIONAL, hedge_enabled: false, session_filter_active: false, open_exposure_pct, breaches: [],
    }
  }
}
