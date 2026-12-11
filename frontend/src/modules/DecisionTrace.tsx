import { useMemo } from 'react'
import { Panel } from '../components/Panel'
import { EChart, axisCommon, type EOption } from '../components/EChart'
import { buf, useTick } from '../lib/store'
import { C, fmtSigned, fmtTime, fmtUsd, pct, short } from '../lib/theme'

const LV = { info: 'text-mute', edge: 'text-buy', warn: 'text-warn', risk: 'text-sell' } as const
const KIND = { buy: 'text-buy', sell: 'text-sell', flatten: 'text-warn', blocked: 'text-sell', hold: 'text-dim', hedge: 'text-info', order: 'text-sell', error: 'text-sell' } as Record<string, string>

/** Decision Trace / Flip Log: uma linha por decisão do motor (topic `trace`). */
export function DecisionTrace() {
  useTick(500)
  const rows = buf.decisions.slice(0, 120)
  const counts = buf.analytics?.decision_counts
  return (
    <Panel title="Decision Trace" sub="flip log" right={
      <span className="flex items-center gap-2 text-[9.5px] normal-case tracking-normal">
        {counts && Object.entries(counts).map(([k, n]) => <span key={k} className={KIND[k.toLowerCase()] ?? 'text-mute'}>{k.toLowerCase()} {n}</span>)}
        <span className="text-buy">● LIVE</span>
      </span>
    }>
      <div className="absolute inset-0 overflow-y-auto px-2 py-1 text-[10.5px] leading-[1.55]">
        {rows.map((d, i) => (
          <div key={`${d.ts}-${i}`} className="flex gap-2 whitespace-nowrap">
            <span className="num shrink-0 text-dim">{fmtTime(d.ts)}</span>
            <span className={`w-[52px] shrink-0 ${KIND[d.kind] ?? 'text-info'}`}>{d.kind}</span>
            {d.symbol && <span className="w-[30px] shrink-0 text-ink">{short(d.symbol)}</span>}
            <span className={`truncate ${LV[d.level]}`} title={d.msg}>{d.msg}</span>
          </div>
        ))}
        {!rows.length && <div className="py-6 text-center text-dim">sem decisões ainda</div>}
        <span className="inline-block h-3 w-1.5 animate-pulse bg-ink/70" />
      </div>
    </Panel>
  )
}

/**
 * Inventory Phase Portrait: estado (inventário líquido em USD, x) contra sua
 * derivada (dq/dt em USD/s suavizada, y). Ciclos fechados em torno da origem =
 * entra e sai sem acumular; deriva para a direita = inventário preso.
 */
export function PhasePortrait() {
  const v = useTick(1000)
  const option = useMemo<EOption>(() => {
    const ph = buf.phase.slice(-300)
    const pts: [number, number][] = []
    for (let i = 5; i < ph.length; i++) {
      const dt = (ph[i].ts - ph[i - 5].ts) / 1000 || 1
      pts.push([ph[i].inv, (ph[i].inv - ph[i - 5].inv) / dt])
    }
    const n = pts.length
    return {
      grid: { left: 40, right: 10, top: 12, bottom: 20 },
      xAxis: { type: 'value', ...axisCommon, name: 'q (USD)', nameLocation: 'end', nameTextStyle: { color: C.dim, fontSize: 9 }, axisLabel: { ...axisCommon.axisLabel, formatter: (x: number) => `$${x.toFixed(0)}` } },
      yAxis: { type: 'value', ...axisCommon, name: 'dq/dt', nameTextStyle: { color: C.dim, fontSize: 9 }, axisLabel: { ...axisCommon.axisLabel, formatter: (y: number) => y.toFixed(1) } },
      series: [
        { type: 'line', data: pts, symbol: 'none', smooth: 0.3, lineStyle: { color: 'rgba(245,184,65,0.35)', width: 1 },
          markLine: { silent: true, symbol: 'none', label: { show: false }, lineStyle: { color: C.line }, data: [{ xAxis: 0 }, { yAxis: 0 }] } },
        { type: 'scatter', data: pts.map((p, i) => ({ value: p, itemStyle: { opacity: 0.15 + (0.85 * i) / Math.max(n, 1) } })), symbolSize: 3, itemStyle: { color: C.warn } },
        { type: 'scatter', data: n ? [pts[n - 1]] : [], symbolSize: 9, itemStyle: { color: C.ink, borderColor: C.warn, borderWidth: 2 } },
      ],
    }
  }, [v])
  const pf = buf.portfolio
  const inv = pf?.positions.reduce((a, p) => a + p.notional_usd, 0) ?? 0
  const maxInv = Math.max(0, ...buf.phase.map((p) => p.inv))
  return (
    <Panel title="Inventory Phase Portrait" sub="q vs dq/dt" right={<span className="text-[9.5px] text-buy">● LIVE</span>}>
      <div className="flex h-full flex-col">
        <div className="relative min-h-0 flex-1"><EChart option={option} /></div>
        <div className="grid shrink-0 grid-cols-2 gap-x-3 border-t border-line px-2.5 py-1.5 text-[10.5px]">
          <div className="col-span-2 flex items-baseline justify-between">
            <span className="text-mute">inventário líquido</span>
            <span className="num text-[15px] font-semibold text-ink">{fmtUsd(inv)}</span>
          </div>
          <div className="flex justify-between"><span className="text-mute">máx residual</span><span className="num text-warn">{fmtUsd(maxInv)}</span></div>
          <div className="flex justify-between"><span className="text-mute">uPnL</span><span className={`num ${(pf?.unrealized_pnl_usd ?? 0) >= 0 ? 'text-buy' : 'text-sell'}`}>{fmtSigned(pf?.unrealized_pnl_usd ?? 0, 4)}</span></div>
          <div className="flex justify-between"><span className="text-mute">imbalance</span><span className="num text-ink">{pct(pf?.position_imbalance_pct).toFixed(2)}%</span></div>
          <div className="flex justify-between"><span className="text-mute">matched</span><span className="num text-buy">{pct(pf?.matched_inventory_pct).toFixed(2)}%</span></div>
        </div>
      </div>
    </Panel>
  )
}
