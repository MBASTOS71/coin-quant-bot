import { useMemo } from 'react'
import { Badge, Panel } from '../components/Panel'
import { EChart, axisCommon, type EOption } from '../components/EChart'
import { buf, useTick } from '../lib/store'
import { C, SYM_COLORS, asPct, fmtTime, fmtUsd, short } from '../lib/theme'

/**
 * Quant Metrics · Inventory & Hedge: por ativo, divergência book vs modelo
 * ((mid - fair)/fair em bps) sincronizada no tempo, com o inventário (USD)
 * em área. À direita, exposição vs limite e estado do hedge.
 */
export function InventoryHedge() {
  const v = useTick(700)
  const syms = buf.hello?.symbols ?? []
  const cap = asPct(buf.hello?.config.max_position_pct ?? 0.2)
  const option = useMemo<EOption>(() => {
    const n = syms.length || 1
    const h = 100 / n
    const grids = syms.map((_, i) => ({ left: 44, right: 44, top: `${i * h + 3}%`, height: `${h - 6}%` }))
    const xAxis = syms.map((_, i) => ({ type: 'time', gridIndex: i, ...axisCommon, splitLine: { show: false }, axisLabel: { ...axisCommon.axisLabel, show: i === n - 1, formatter: (t: number) => fmtTime(t).slice(0, 5) } }))
    const yAxis = syms.flatMap((s, i) => [
      { type: 'value', gridIndex: i, scale: true, splitNumber: 2, ...axisCommon, name: short(s), nameLocation: 'middle', nameGap: 32, nameTextStyle: { color: SYM_COLORS[s], fontSize: 9 },
        axisLabel: { ...axisCommon.axisLabel, formatter: (y: number) => `${y.toFixed(0)}` } },
      { type: 'value', gridIndex: i, min: 0, splitNumber: 2, ...axisCommon, splitLine: { show: false }, axisLabel: { ...axisCommon.axisLabel, formatter: (y: number) => `$${y.toFixed(0)}` } },
    ])
    const series = syms.flatMap((s, i) => {
      const pts = (buf.points[s] ?? []).filter((_, j, a) => j % 4 === 0 || j === a.length - 1)
      return [
        { type: 'line', xAxisIndex: i, yAxisIndex: i * 2, symbol: 'none', data: pts.map((p) => [p.ts, ((p.mid - p.fair) / p.fair) * 1e4]), lineStyle: { color: SYM_COLORS[s], width: 1 },
          markLine: { silent: true, symbol: 'none', label: { show: false }, lineStyle: { color: C.line }, data: [{ yAxis: 0 }] } },
        { type: 'line', xAxisIndex: i, yAxisIndex: i * 2 + 1, symbol: 'none', step: 'end', data: buf.phase.map((p) => [p.ts, p.pos[s] ?? 0]), lineStyle: { width: 0 }, areaStyle: { color: 'rgba(16,217,160,0.16)' } },
      ]
    })
    return { grid: grids, xAxis, yAxis, series }
  }, [v, syms.length])
  const hi = buf.analytics?.hedge
  const hedge = hi?.enabled ?? buf.hello?.config.hedge_enabled ?? false
  return (
    <Panel title="Quant Metrics" sub="inventory & hedge · divergência book−modelo (bps)" right={<Badge tone={hedge ? 'info' : 'dim'}>HEDGE {hedge ? 'ON' : 'OFF'}</Badge>}>
      <div className="absolute inset-y-0 left-0 right-[150px]"><EChart option={option} /></div>
      <div className="absolute inset-y-0 right-0 flex w-[150px] flex-col gap-2 border-l border-line p-2.5 text-[10px]">
        <div className="text-[9.5px] uppercase tracking-[0.12em] text-dim">Exposição / limite {cap.toFixed(0)}%</div>
        {syms.map((s) => {
          const p = buf.portfolio?.positions.find((x) => x.symbol === s)
          const ex = asPct(p?.exposure_pct ?? 0)
          return (
            <div key={s}>
              <div className="flex justify-between"><span style={{ color: SYM_COLORS[s] }}>{short(s)}</span><span className="num text-ink">{fmtUsd(p?.notional_usd ?? 0)} · {ex.toFixed(1)}%</span></div>
              <div className="relative mt-0.5 h-1.5 bg-panel2">
                <div className={`h-full ${ex > cap ? 'bg-sell' : ex > cap * 0.8 ? 'bg-warn' : 'bg-buy/80'}`} style={{ width: `${Math.min(100, (ex / Math.max(cap, 1)) * 100)}%` }} />
              </div>
              {p && p.qty > 0 && <div className={`num mt-0.5 text-[9.5px] ${p.unrealized_pnl_usd >= 0 ? 'text-buy' : 'text-sell'}`}>uPnL {p.unrealized_pnl_usd >= 0 ? '+' : ''}{p.unrealized_pnl_usd.toFixed(4)}</div>}
            </div>
          )
        })}
        <div className="mt-auto rounded-[2px] border border-line bg-panel2 p-1.5 text-[9.5px] leading-snug text-mute">
          Hedge {hedge ? <span className="text-info">{hi?.action ?? 'ativo'}</span> : <span className="text-warn">desligado</span>} · spot 1×
          {hi && hedge && <div className="num text-ink">alvo {fmtUsd(hi.target_notional)}</div>}
          {hi && Object.keys(hi.betas).length > 0 && <div className="num">β {Object.entries(hi.betas).map(([k, b]) => `${short(k)} ${b.toFixed(2)}`).join(' · ')}</div>}
          {hi?.reason && <div className="truncate text-dim" title={hi.reason}>{hi.reason}</div>}
        </div>
      </div>
    </Panel>
  )
}
