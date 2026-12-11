export const C = {
  bg: '#0B0E14', panel: '#0F131B', line: '#1E2633', grid: '#161D29', dim: '#5B6678', mute: '#8A95A8', ink: '#D7DEE9',
  buy: '#10D9A0', sell: '#FF5F57', warn: '#F5B841', info: '#4FA3FF', violet: '#A78BFA',
}
export const SYM_COLORS: Record<string, string> = {
  'BTC/USDT': '#F5B841', 'ETH/USDT': '#4FA3FF', 'SOL/USDT': '#A78BFA', 'SUI/USDT': '#10D9A0',
}
export const MONO = '"JetBrains Mono", "IBM Plex Mono", ui-monospace, Menlo, Consolas, monospace'

export const fmtUsd = (x: number, d = 2) => `${x < 0 ? '-' : ''}$${Math.abs(x).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })}`
export const fmtSigned = (x: number, d = 2) => `${x >= 0 ? '+' : '-'}$${Math.abs(x).toFixed(d)}`
export const fmtPx = (x: number) => x >= 1000 ? x.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : x >= 10 ? x.toFixed(2) : x >= 1 ? x.toFixed(4) : x >= 0.1 ? x.toFixed(5) : x.toPrecision(5)
export const fmtPct = (x: number, d = 2) => `${x.toFixed(d)}%`
export const fmtTime = (ts: number) => new Date(ts).toISOString().slice(11, 19)
export const short = (s: string) => s.split('/')[0]
/** Moeda de cotação da banca: USDT na cripto, USD em ações/câmbio. */
export const quoteOf = (syms?: string[]) => syms?.[0]?.split('/')[1] ?? 'USDT'
export function median(a: number[]) {
  if (!a.length) return 0
  const s = [...a].sort((x, y) => x - y)
  const m = s.length >> 1
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2
}
/**
 * Todo campo `*_pct` / `win_rate` do contrato é FRAÇÃO (0..1), como em
 * engine/config.py (max_position_pct=0.20) e engine/execution/portfolio.py.
 * Converte para % só na exibição. (Exceção: analytics.performance.win_rate_pct já vem em %.)
 */
export const pct = (x: number | undefined | null) => (x ?? 0) * 100
