import type { Point } from '../lib/model'

/** Agrega pontos sub-segundo para 1/s (Lightweight Charts exige tempo único e crescente). */
export function perSecond(points: Point[]): Point[] {
  const out: Point[] = []
  let lastSec = -1
  // tick e kalman chegam com relógios diferentes e podem vir fora de ordem;
  // o lightweight-charts exige tempo estritamente crescente (senão a tela quebra)
  for (const p of points) {
    const s = Math.floor(p.ts / 1000)
    if (s === lastSec) out[out.length - 1] = p
    else if (s > lastSec) { out.push(p); lastSec = s }
  }
  return out
}
export const sec = (ts: number) => Math.floor(ts / 1000) as import('lightweight-charts').UTCTimestamp

export const lwBase = {
  layout: { background: { color: 'transparent' }, textColor: '#5B6678', fontSize: 9, fontFamily: 'ui-monospace, Menlo, monospace', attributionLogo: false,
    panes: { separatorColor: '#1E2633', separatorHoverColor: '#1E2633' } },
  grid: { vertLines: { color: '#131924' }, horzLines: { color: '#131924' } },
  rightPriceScale: { borderColor: '#1E2633' },
  timeScale: { borderColor: '#1E2633', timeVisible: true, secondsVisible: true, rightOffset: 2 },
  crosshair: { horzLine: { color: '#2A3446', labelBackgroundColor: '#1E2633' }, vertLine: { color: '#2A3446', labelBackgroundColor: '#1E2633' } },
  autoSize: true,
} as const
