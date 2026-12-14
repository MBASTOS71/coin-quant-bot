import { useEffect, useRef, useState } from 'react'
import { create } from 'zustand'
import type { Decision, FillView, Level, PhasePoint, Point } from './model'
import type { Analytics, Hello, KalmanState, OrderBookL2, Portfolio, RiskState, Signal, Tick, WsEnvelope } from './schema'

/**
 * Buffers mutáveis fora do React (sem cópia a cada mensagem).
 * O cliente WS acumula envelopes e chama apply() em lote uma vez por
 * requestAnimationFrame; a store só incrementa `version`, e cada painel
 * decide com useTick(ms) quando redesenhar.
 */
export const MAX_POINTS = 2400
export const MAX_FILLS = 400
const MAX_PULSES = 60
/** Uma ação do robô: compra, venda ou sinal rejeitado pelo risco. */
export interface Pulse { symbol: string; kind: 'buy' | 'sell' | 'reject'; usd: number; edge: number; at: number }
const lastReject: Record<string, number> = {}
function pulse(p: Omit<Pulse, 'at'>) {
  if (p.kind === 'reject') { // no máx. 1 linha cinza por ativo a cada 3 s
    const now = performance.now()
    if (now - (lastReject[p.symbol] ?? -1e9) < 3000) return
    lastReject[p.symbol] = now
  }
  buf.pulses.push({ ...p, at: performance.now() })
  if (buf.pulses.length > MAX_PULSES) buf.pulses.splice(0, buf.pulses.length - MAX_PULSES)
}
export const MAX_DECISIONS = 300
export const MAX_SCORED = 40

/** Decisão relevante do robô (compra, venda, saída ou sinal barrado) com nota 0-100. */
export interface Scored {
  id: string; ts: number; symbol: string; action: 'BUY' | 'SELL' | 'FLATTEN' | 'BLOCKED'
  price: number; edge: number; threshold: number; passed: number; total: number
  confidence: number | null; score: number; at: number; failed: string[]
}

/**
 * Nota (0-100) = força da vantagem (até 60) + regras de risco aprovadas (até 25)
 * + confiança do modelo (até 15). Vantagem = 2x o limiar já dá os 60 pontos.
 */
export function scoreOf(edge: number, threshold: number, passed: number, total: number, conf: number | null) {
  const ratio = threshold > 0 ? Math.max(0, edge) / threshold : 0
  const e = Math.min(1, ratio / 2) * 60
  const r = total ? (passed / total) * 25 : 12.5
  const c = conf == null ? 7.5 : Math.max(0, Math.min(1, conf)) * 15
  return Math.round(Math.max(0, Math.min(100, e + r + c)))
}

const lastScoredBlock: Record<string, number> = {}
export const MAX_PHASE = 600

export const buf = {
  points: {} as Record<string, Point[]>,
  last: {} as Record<string, Point>,
  tick: {} as Record<string, Tick>,
  kalman: {} as Record<string, KalmanState>,
  signal: {} as Record<string, Signal>,
  books: {} as Record<string, OrderBookL2>,
  fills: [] as FillView[], // mais recente primeiro
  decisions: [] as Decision[], // mais recente primeiro
  phase: [] as PhasePoint[],
  portfolio: null as Portfolio | null,
  risk: null as RiskState | null,
  hello: null as Hello | null,
  analytics: null as Analytics | null,
  lastMsgAt: 0,
  /** fila de ações para o Neural Shell desenhar (consumida pela cena 3D) */
  pulses: [] as Pulse[],
  /** decisões com nota para a Score Ladder (mais recente primeiro) */
  scored: [] as Scored[],
}

function push<T>(arr: T[], x: T, max: number) {
  arr.push(x)
  if (arr.length > max) arr.splice(0, arr.length - max)
}
function unshift<T>(arr: T[], x: T, max: number) {
  arr.unshift(x)
  if (arr.length > max) arr.length = max
}

/** Gera um ponto da série a partir do último tick/kalman/signal do símbolo. */
function mkPoint(sym: string, ts: number): Point | null {
  const t = buf.tick[sym]
  if (!t) return null
  const k = buf.kalman[sym]
  const s = buf.signal[sym]
  const fair = k?.fair ?? s?.fair_price ?? t.microprice
  return {
    ts, bid: t.bid, ask: t.ask, mid: t.mid, micro: t.microprice, fair,
    fair_std: k ? Math.sqrt(Math.max(k.variance, 0)) : 0,
    innovation: k?.innovation_std ?? 0, gain: k?.gain ?? 0,
    edge_bps: s?.edge_buy_bps ?? ((fair - t.ask) / t.ask) * 1e4,
    edge_sell_bps: s?.edge_sell_bps ?? ((t.bid - fair) / t.bid) * 1e4,
    threshold_bps: s?.threshold_bps ?? 0, vwap: s?.vwap ?? t.mid,
  }
}

const ACTION_LEVEL: Record<string, Level> = { BUY: 'edge', SELL: 'edge', HOLD: 'info', HEDGE: 'info', FLATTEN: 'warn', BLOCKED: 'risk' }

export function apply(m: WsEnvelope) {
  buf.lastMsgAt = Date.now()
  switch (m.topic) {
    case 'hello':
      buf.hello = m.data
      { // outra instância (ações/câmbio): seleciona o 1º ativo se o atual não existir
        const syms = m.data.symbols ?? []
        if (syms.length && !syms.includes(useUI.getState().selected)) useUI.getState().select(syms[0])
      }
      for (const s of m.data.symbols) buf.points[s] ??= []
      break
    case 'tick': {
      const sym = m.data.symbol
      buf.tick[sym] = m.data
      // sem kalman recente, o tick também alimenta a série
      const k = buf.kalman[sym]
      if (!k || m.data.ts - k.ts > 2000) {
        const p = mkPoint(sym, m.data.ts)
        if (p) { push((buf.points[sym] ??= []), p, MAX_POINTS); buf.last[sym] = p }
      }
      break
    }
    case 'kalman': {
      const sym = m.data.symbol
      buf.kalman[sym] = m.data
      const p = mkPoint(sym, m.data.ts)
      if (p) { push((buf.points[sym] ??= []), p, MAX_POINTS); buf.last[sym] = p }
      break
    }
    case 'signal':
      buf.signal[m.data.symbol] = m.data
      break
    case 'book':
      buf.books[m.data.symbol] = m.data
      break
    case 'fill': {
      const f = m.data
      const kind = f.kind ?? f.side
      const edge_bps = f.side === 'BUY' ? (buf.signal[f.symbol]?.edge_buy_bps ?? 0) : (buf.signal[f.symbol]?.edge_sell_bps ?? 0)
      unshift(buf.fills, { ...f, kind, edge_bps }, MAX_FILLS)
      if (kind === 'BUY' || kind === 'SELL') pulse({ symbol: f.symbol, kind: kind === 'BUY' ? 'buy' : 'sell', usd: f.notional_usd, edge: edge_bps })
      break
    }
    case 'order': {
      const o = m.data
      if (o.status === 'REJECTED' || o.status === 'CANCELED') {
        unshift(buf.decisions, { ts: o.ts, symbol: o.symbol, kind: 'order', level: 'risk', msg: `${o.side} ${o.symbol} ${o.status}${o.reason ? `: ${o.reason}` : ''}` }, MAX_DECISIONS)
      }
      break
    }
    case 'trace': {
      const t = m.data
      const failed = (t.checks ?? []).filter((c) => !c.passed).map((c) => c.rule)
      if (t.action === 'BLOCKED') pulse({ symbol: t.symbol, kind: 'reject', usd: 0, edge: t.edge_bps ?? 0 })
      if (t.action === 'BUY' || t.action === 'SELL' || t.action === 'FLATTEN' || t.action === 'BLOCKED') {
        // sinais barrados: no máx. 1 por ativo a cada 30 s, para a escada não virar ruído
        const now = performance.now()
        if (t.action !== 'BLOCKED' || now - (lastScoredBlock[t.symbol] ?? -1e9) > 30000) {
          if (t.action === 'BLOCKED') lastScoredBlock[t.symbol] = now
          const checks = t.checks ?? []
          const passed = checks.filter((c) => c.passed).length
          const sig = buf.signal[t.symbol]
          const edge = t.edge_bps ?? (t.action === 'SELL' ? sig?.edge_sell_bps : sig?.edge_buy_bps) ?? 0
          const threshold = t.threshold_bps ?? sig?.threshold_bps ?? 0
          const price = (t.action === 'BUY' ? t.best_ask : t.action === 'SELL' || t.action === 'FLATTEN' ? t.best_bid : null)
            ?? buf.tick[t.symbol]?.mid ?? t.fair_price ?? 0
          const conf = sig?.confidence ?? null
          unshift(buf.scored, {
            id: t.id, ts: t.ts, symbol: t.symbol, action: t.action, price, edge, threshold,
            passed, total: checks.length, confidence: conf, at: now, failed,
            score: scoreOf(edge, threshold, passed, checks.length, conf),
          }, MAX_SCORED)
        }
      }
      unshift(buf.decisions, {
        ts: t.ts, symbol: t.symbol, kind: t.action.toLowerCase(), level: ACTION_LEVEL[t.action] ?? 'info',
        msg: failed.length ? `${t.message} [x ${failed.join(', ')}]` : t.message,
      }, MAX_DECISIONS)
      break
    }
    case 'portfolio': {
      buf.portfolio = m.data
      const inv = m.data.positions.reduce((a, p) => a + p.notional_usd, 0)
      const lastP = buf.phase[buf.phase.length - 1]
      if (!lastP || m.data.ts - lastP.ts >= 1000) push(buf.phase, { ts: m.data.ts, inv, equity: m.data.equity_usd, pos: Object.fromEntries(m.data.positions.map((p) => [p.symbol, p.notional_usd])) }, MAX_PHASE)
      break
    }
    case 'risk':
      buf.risk = m.data
      break
    case 'analytics':
      buf.analytics = m.data
      break
    case 'error':
      unshift(buf.decisions, { ts: m.ts, kind: 'error', level: 'risk', msg: `${m.data.code}: ${m.data.message}` }, MAX_DECISIONS)
      break
  }
}

/** VWAP de fills por ativo e lado, a partir do buffer de fills (últimos MAX_FILLS). */
export function fillVwap(symbol: string) {
  let bpq = 0, bq = 0, spq = 0, sq = 0
  for (const f of buf.fills) {
    if (f.symbol !== symbol || f.kind === 'SETTLED') continue
    if (f.side === 'BUY') { bpq += f.price * f.qty; bq += f.qty } else { spq += f.price * f.qty; sq += f.qty }
  }
  return { buy: bq ? bpq / bq : null, sell: sq ? spq / sq : null }
}

interface UIState {
  version: number
  connected: boolean
  source: 'ws' | 'mock' | 'none'
  url: string
  selected: string
  torus: boolean
  bump: () => void
  setConn: (connected: boolean, source: UIState['source'], url: string) => void
  select: (s: string) => void
  toggleTorus: () => void
}

export const useUI = create<UIState>((set) => ({
  version: 0,
  connected: false,
  source: 'none',
  url: '',
  selected: 'BTC/USDT',
  torus: true, // Neural Shell ligado por padrão (o usuário pode desligar)
  bump: () => set((s) => ({ version: s.version + 1 })),
  setConn: (connected, source, url) => set({ connected, source, url }),
  select: (selected) => set({ selected }),
  toggleTorus: () => set((s) => ({ torus: !s.torus })),
}))

/** Versão com throttle: o componente re-renderiza no máximo a cada `ms`. */
export function useTick(ms = 250) {
  const version = useUI((s) => s.version)
  const [v, setV] = useState(version)
  const last = useRef(0)
  const timer = useRef<number | undefined>(undefined)
  useEffect(() => {
    const now = performance.now()
    const wait = ms - (now - last.current)
    if (wait <= 0) {
      last.current = now
      setV(version)
    } else if (timer.current === undefined) {
      timer.current = window.setTimeout(() => {
        timer.current = undefined
        last.current = performance.now()
        setV(useUI.getState().version)
      }, wait)
    }
  }, [version, ms])
  useEffect(() => () => window.clearTimeout(timer.current), [])
  return v
}
