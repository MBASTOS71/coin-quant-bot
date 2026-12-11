import { useMemo } from 'react'
import { Panel } from '../components/Panel'
import { EChart, type EOption } from '../components/EChart'
import { buf, useTick } from '../lib/store'
import { C, fmtUsd, median, short } from '../lib/theme'

const BUCKETS = 30
const BUCKET_S = 20

/** Fill Arrival · Edge Buys: heatmap de fills por ativo/direção nos últimos 10 min. */
export function FillArrival() {
  const v = useTick(1000)
  const syms = buf.hello?.symbols ?? []
  const { option, stats } = useMemo(() => {
    const now = Date.now()
    const rows = syms.flatMap((s) => [`${short(s)} BUY`, `${short(s)} SELL`])
    const grid = new Map<string, number>()
    const fills = buf.fills.filter((f) => f.kind === 'BUY' || f.kind === 'SELL')
    for (const f of fills) {
      const b = BUCKETS - 1 - Math.floor((now - f.ts) / 1000 / BUCKET_S)
      if (b < 0) continue
      const r = rows.indexOf(`${short(f.symbol)} ${f.side}`)
      if (r < 0) continue
      const k = `${b}:${r}`
      grid.set(k, (grid.get(k) ?? 0) + 1)
    }
    const data: [number, number, number][] = []
    for (let b = 0; b < BUCKETS; b++) for (let r = 0; r < rows.length; r++) data.push([b, r, grid.get(`${b}:${r}`) ?? 0])
    const max = Math.max(2, ...data.map((d) => d[2]))

    // métricas
    const win = fills.filter((f) => now - f.ts <= 10 * 60_000)
    const buys = win.filter((f) => f.side === 'BUY')
    const mins = Math.min(10, Math.max(1, (now - (fills[fills.length - 1]?.ts ?? now)) / 60_000))
    const notional = win.map((f) => f.notional_usd)
    // tempo entre pernas: BUY -> próximo SELL do mesmo ativo
    const holds: number[] = []
    const open: Record<string, number> = {}
    for (const f of [...fills].reverse()) {
      if (f.side === 'BUY') open[f.symbol] = f.ts
      else if (open[f.symbol]) { holds.push((f.ts - open[f.symbol]) / 1000); delete open[f.symbol] }
    }
    const lat = win.map((f) => f.latency_ms ?? 0).filter(Boolean)
    const slip = win.map((f) => f.slippage_bps ?? 0)
    const stats = {
      buyPerMin: buys.length / mins, perHr: (win.length / mins) * 60,
      avg: notional.length ? notional.reduce((a, b) => a + b, 0) / notional.length : 0, med: median(notional),
      hold: median(holds), lat: median(lat), slip: slip.length ? slip.reduce((a, b) => a + b, 0) / slip.length : 0,
      maxSlip: Math.max(0, ...slip),
    }
    const option: EOption = {
      grid: { left: 62, right: 6, top: 4, bottom: 16 },
      xAxis: { type: 'category', data: Array.from({ length: BUCKETS }, (_, i) => i), axisLine: { show: false }, axisTick: { show: false }, splitArea: { show: false },
        axisLabel: { color: '#5B6678', fontSize: 9, interval: BUCKETS - 1, formatter: (i: string) => (Number(i) === 0 ? `-${(BUCKETS * BUCKET_S) / 60}m` : 'agora') } },
      yAxis: { type: 'category', data: rows, inverse: true, axisLine: { show: false }, axisTick: { show: false },
        axisLabel: { color: '#8A95A8', fontSize: 9, fontFamily: 'ui-monospace, Menlo, monospace' } },
      visualMap: { show: false, min: 0, max, inRange: { color: ['#141A25', '#3A4250', '#8A6D2A', C.warn, '#FFE08A'] } },
      series: [{ type: 'heatmap', data, itemStyle: { borderColor: '#0F131B', borderWidth: 2 } }],
    }
    return { option, stats }
  }, [v, syms.length])
  return (
    <Panel title="Fill Arrival" sub="edge buys · 20s buckets">
      <div className="flex h-full flex-col">
        <div className="relative min-h-[150px] flex-1"><EChart option={option} /></div>
        <div className="grid shrink-0 grid-cols-2 gap-x-4 gap-y-0.5 border-t border-line px-2.5 py-2 text-[10.5px]">
          <Row k="BUY fills / min" val={stats.buyPerMin.toFixed(2)} />
          <Row k="fills / hr" val={stats.perHr.toFixed(1)} />
          <Row k="avg fill" val={fmtUsd(stats.avg)} />
          <Row k="median fill" val={fmtUsd(stats.med)} />
          <Row k="2ª perna · mediana" val={`+${stats.hold.toFixed(1)}s`} tone="buy" />
          <Row k="latência sinal→fill" val={`${stats.lat.toFixed(0)}ms`} />
          <Row k="slippage médio" val={`${stats.slip.toFixed(2)}bps`} />
          <Row k="slippage máx" val={`${stats.maxSlip.toFixed(2)}bps`} tone={stats.maxSlip > 10 ? 'sell' : undefined} />
        </div>
      </div>
    </Panel>
  )
}

function Row({ k, val, tone }: { k: string; val: string; tone?: 'buy' | 'sell' }) {
  return (
    <div className="flex justify-between gap-2">
      <span className="truncate text-mute">{k}</span>
      <span className={`num ${tone === 'buy' ? 'text-buy' : tone === 'sell' ? 'text-sell' : 'text-ink'}`}>{val}</span>
    </div>
  )
}
