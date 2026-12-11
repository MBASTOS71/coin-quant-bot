/** Modelo interno (visão) que os painéis consomem. Derivado do fio em store.apply(). */
import type { Fill, Side } from './schema'

export type Level = 'info' | 'edge' | 'warn' | 'risk'

/** Um ponto da série por símbolo: tick + último kalman + último signal. */
export interface Point {
  ts: number
  bid: number
  ask: number
  mid: number
  micro: number
  fair: number
  fair_std: number
  innovation: number // padronizada
  gain: number
  edge_bps: number
  edge_sell_bps: number
  threshold_bps: number
  vwap: number
}

export interface FillView extends Fill {
  kind: NonNullable<Fill['kind']>
  side: Side
  /** edge no momento do fill (do último signal do símbolo) */
  edge_bps: number
}

export interface Decision {
  ts: number
  symbol?: string
  kind: string
  level: Level
  msg: string
}

export interface PhasePoint { ts: number; inv: number; equity: number; pos: Record<string, number> }
