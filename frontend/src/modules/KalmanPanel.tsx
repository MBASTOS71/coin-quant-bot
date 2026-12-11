import { useMemo } from 'react'
import { Panel } from '../components/Panel'
import { EChart, axisCommon, type EOption } from '../components/EChart'
import { buf, useTick, useUI } from '../lib/store'
import { C, fmtPx, fmtTime, short } from '../lib/theme'

function acf(x: number[], lags: number) {
  const n = x.length
  const m = x.reduce((a, b) => a + b, 0) / (n || 1)
  const d = x.map((v) => v - m)
  const c0 = d.reduce((a, b) => a + b * b, 0) || 1
  return Array.from({ length: lags }, (_, k) => {
    let s = 0
    for (let i = k + 1; i < n; i++) s += d[i] * d[i - k - 1]
    return s / c0
  })
}

/** State-Space Estimator: Kalman local-level sobre o microprice. */
export function KalmanPanel() {
  const v = useTick(500)
  const sel = useUI((s) => s.selected)
  const { option, st } = useMemo(() => {
    const all = buf.points[sel] ?? []
    const pts = all.slice(-480)
    const inn = pts.map((p) => p.innovation)
    const remote = buf.analytics?.kalman?.[sel]?.acf
    const rho = remote?.length ? remote.slice(0, 20) : acf(inn, 20)
    const band = 1.96 / Math.sqrt(Math.max(inn.length, 1))
    const lab = (t: number) => fmtTime(t).slice(3)
    const ax = (i: number, extra = {}) => ({ type: 'time', gridIndex: i, ...axisCommon, splitLine: { show: false }, axisLabel: { ...axisCommon.axisLabel, formatter: lab }, ...extra })
    const ya = (i: number, extra = {}) => ({ type: 'value', gridIndex: i, scale: true, splitNumber: 3, ...axisCommon, ...extra })
    const title = (text: string, left: string, top: string) => ({ text, left, top, textStyle: { color: '#5B6678', fontSize: 9, fontWeight: 'normal', fontFamily: 'ui-monospace, Menlo, monospace' } })
    const option: EOption = {
      title: [
        title('OBSERVADO (microprice) · FAIR x̂ ± 2σ', '1%', '0%'), title('INOVAÇÕES PADRONIZADAS  y/√S', '51%', '0%'),
        title('GANHO DE KALMAN  K', '1%', '52%'), title('ACF INOVAÇÕES · LAGS 1–20 · CHECK DE RUÍDO BRANCO', '51%', '52%'),
      ],
      grid: [
        { left: '6%', right: '52%', top: '9%', height: '36%' }, { left: '55%', right: '2%', top: '9%', height: '36%' },
        { left: '6%', right: '52%', top: '61%', height: '31%' }, { left: '55%', right: '2%', top: '61%', height: '31%' },
      ],
      xAxis: [ax(0), ax(1), ax(2), { type: 'category', gridIndex: 3, data: rho.map((_, i) => i + 1), ...axisCommon, splitLine: { show: false } }],
      yAxis: [ya(0, { axisLabel: { ...axisCommon.axisLabel, formatter: (y: number) => fmtPx(y) } }), ya(1, { min: -4, max: 4 }), ya(2), ya(3, { min: -0.5, max: 1, scale: false })],
      series: [
        { type: 'line', xAxisIndex: 0, yAxisIndex: 0, symbol: 'none', data: pts.map((p) => [p.ts, p.fair - 2 * p.fair_std]), lineStyle: { width: 0 }, stack: 'band' },
        { type: 'line', xAxisIndex: 0, yAxisIndex: 0, symbol: 'none', data: pts.map((p) => [p.ts, 4 * p.fair_std]), lineStyle: { width: 0 }, stack: 'band', areaStyle: { color: 'rgba(79,163,255,0.14)' } },
        { type: 'line', xAxisIndex: 0, yAxisIndex: 0, symbol: 'none', data: pts.map((p) => [p.ts, p.micro]), lineStyle: { color: '#5B6678', width: 1 } },
        { type: 'line', xAxisIndex: 0, yAxisIndex: 0, symbol: 'none', data: pts.map((p) => [p.ts, p.fair]), lineStyle: { color: C.info, width: 1.6 } },
        { type: 'bar', xAxisIndex: 1, yAxisIndex: 1, barWidth: 1, data: pts.map((p) => ({ value: [p.ts, p.innovation], itemStyle: { color: Math.abs(p.innovation) > 2 ? C.warn : 'rgba(79,163,255,0.7)' } })),
          markLine: { silent: true, symbol: 'none', label: { show: false }, lineStyle: { color: C.sell, type: 'dashed', opacity: 0.6 }, data: [{ yAxis: 2 }, { yAxis: -2 }] } },
        { type: 'line', xAxisIndex: 2, yAxisIndex: 2, symbol: 'none', data: pts.map((p) => [p.ts, p.gain]), lineStyle: { color: C.violet, width: 1.4 }, areaStyle: { color: 'rgba(167,139,250,0.12)' } },
        { type: 'bar', xAxisIndex: 3, yAxisIndex: 3, barWidth: '55%', data: rho.map((r) => ({ value: r, itemStyle: { color: Math.abs(r) > band ? C.warn : C.info } })),
          markLine: { silent: true, symbol: 'none', label: { show: false }, lineStyle: { color: C.dim, type: 'dashed' }, data: [{ yAxis: band }, { yAxis: -band }, { yAxis: 0 }] } },
      ],
    }
    const last = all[all.length - 1]
    const out = inn.filter((x) => Math.abs(x) > 2).length
    const mean = inn.reduce((a, b) => a + b, 0) / (inn.length || 1)
    const lb = rho.filter((r) => Math.abs(r) > band).length
    const ka = buf.analytics?.kalman?.[sel]
    return { option, st: { last, out, mean, lb, n: inn.length, nl: rho.length, slope: ka?.slope_bps_s } }
  }, [v, sel])
  return (
    <Panel title="State-Space Estimator" sub={`kalman local-level · ${short(sel)}`} right={
      <span className="num flex gap-3 text-[9.5px] normal-case tracking-normal text-mute">
        <span>K <span className="text-violet">{st.last?.gain.toFixed(4) ?? '—'}</span></span>
        <span>σ <span className="text-info">{st.last ? fmtPx(st.last.fair_std) : '—'}</span></span>
        <span>μ inov <span className="text-ink">{st.mean.toFixed(3)}</span></span>
        <span>|y|&gt;2σ <span className={st.out / Math.max(st.n, 1) > 0.08 ? 'text-warn' : 'text-ink'}>{st.out}/{st.n}</span></span>
        {st.slope != null && <span>slope <span className="text-ink">{st.slope.toFixed(2)}bps/s</span></span>}
        <span>ACF fora <span className={st.lb > 2 ? 'text-warn' : 'text-buy'}>{st.lb}/{st.nl}</span></span>
      </span>
    }>
      <EChart option={option} />
    </Panel>
  )
}
