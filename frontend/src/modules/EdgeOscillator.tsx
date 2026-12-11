import { useEffect, useRef } from 'react'
import { createChart, createSeriesMarkers, HistogramSeries, LineSeries, type IChartApi, type ISeriesApi, type ISeriesMarkersPluginApi, type Time } from 'lightweight-charts'
import { Panel, Stat } from '../components/Panel'
import { lwBase, perSecond, sec } from '../components/LWChart'
import { buf, useTick, useUI } from '../lib/store'
import { C, pct, short } from '../lib/theme'

/**
 * Model-Book Edge Oscillator: fair (Kalman) vs mid do livro no painel de cima;
 * edge de compra em bps no de baixo. Barras verdes = edge >= limiar (2x custo),
 * coral = edge de venda >= limiar, cinza = sem vantagem.
 */
export function EdgeOscillator() {
  const v = useTick(250)
  const sel = useUI((s) => s.selected)
  const el = useRef<HTMLDivElement>(null)
  const refs = useRef<{ chart: IChartApi; mid: ISeriesApi<'Line'>; fair: ISeriesApi<'Line'>; edge: ISeriesApi<'Histogram'>; thr: ISeriesApi<'Line'>; markers: ISeriesMarkersPluginApi<Time> } | null>(null)

  useEffect(() => {
    if (!el.current) return
    const chart = createChart(el.current, { ...lwBase })
    const mid = chart.addSeries(LineSeries, { color: '#8A95A8', lineWidth: 1, priceLineVisible: false, lastValueVisible: true, title: 'book' })
    const fair = chart.addSeries(LineSeries, { color: C.warn, lineWidth: 2, priceLineVisible: false, title: 'fair' })
    const edge = chart.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: true, priceFormat: { type: 'price', precision: 1, minMove: 0.1 } }, 1)
    const thr = chart.addSeries(LineSeries, { color: C.buy, lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false }, 1)
    chart.panes()[0]?.setStretchFactor(1.4)
    const markers = createSeriesMarkers(mid, [])
    refs.current = { chart, mid, fair, edge, thr, markers }
    return () => { chart.remove(); refs.current = null }
  }, [])

  useEffect(() => {
    const r = refs.current
    if (!r) return
    const pts = perSecond(buf.points[sel] ?? [])
    r.mid.setData(pts.map((p) => ({ time: sec(p.ts), value: p.mid })))
    r.fair.setData(pts.map((p) => ({ time: sec(p.ts), value: p.fair })))
    r.edge.setData(pts.map((p) => ({
      time: sec(p.ts), value: p.edge_bps,
      color: p.edge_bps >= p.threshold_bps && p.threshold_bps > 0 ? C.buy : p.edge_sell_bps >= p.threshold_bps && p.threshold_bps > 0 ? C.sell : p.edge_bps >= 0 ? 'rgba(16,217,160,0.28)' : 'rgba(255,95,87,0.28)',
    })))
    r.thr.setData(pts.map((p) => ({ time: sec(p.ts), value: p.threshold_bps })))
    const t0 = pts[0]?.ts ?? 0
    const fills = buf.fills.filter((f) => f.symbol === sel && f.kind !== 'SETTLED' && f.ts >= t0).slice(0, 60).reverse()
    r.markers.setMarkers(fills.map((f) => ({
      time: sec(f.ts), position: f.side === 'BUY' ? 'belowBar' : 'aboveBar', shape: f.side === 'BUY' ? 'arrowUp' : 'arrowDown',
      color: f.side === 'BUY' ? C.buy : C.sell, size: 0.6,
    })))
  }, [v, sel])

  const last = buf.last[sel]
  const pf = buf.portfolio
  return (
    <Panel title="Model-Book Edge Oscillator" sub={`${short(sel)} · fair (Kalman) vs book · edge bps`}>
      <div className="absolute inset-y-0 left-0 right-[118px]" ref={el} />
      <div className="absolute inset-y-0 right-0 flex w-[118px] flex-col justify-around border-l border-line px-2.5 py-1">
        <Stat small label="Model-book edge" value={last ? `${last.edge_bps >= 0 ? '+' : ''}${last.edge_bps.toFixed(1)}bps` : '—'} tone={last && last.edge_bps >= last.threshold_bps ? 'buy' : last && last.edge_bps < 0 ? 'sell' : undefined} />
        <Stat small label="Limiar 2x custo" value={last ? `${last.threshold_bps.toFixed(1)}bps` : '—'} tone="warn" />
        <Stat small label="Matched inv" value={`${pct(pf?.matched_inventory_pct).toFixed(2)}%`} tone="info" />
        <Stat small label="Pos imbalance" value={`${pct(pf?.position_imbalance_pct).toFixed(2)}%`} />
        <Stat small label="Trades / hr" value={(pf?.trades_per_hour ?? 0).toFixed(1)} />
      </div>
    </Panel>
  )
}
