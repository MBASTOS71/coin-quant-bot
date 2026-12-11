import { useMemo } from 'react'
import { Badge, Panel, Stat } from '../components/Panel'
import { EChart, axisCommon, type EOption } from '../components/EChart'
import { buf, useTick, useUI } from '../lib/store'
import { C, fmtPx, fmtSigned, fmtUsd, short } from '../lib/theme'

export function WalletPnL() {
  useTick(400)
  const pf = buf.portfolio
  const h = buf.hello
  const sel = useUI((s) => s.selected)
  const pnl = pf ? pf.equity_usd - pf.starting_equity_usd : 0
  const pnlPct = pf ? (pnl / pf.starting_equity_usd) * 100 : 0
  const day = pf ? ((pf.equity_usd - pf.day_start_equity_usd) / pf.day_start_equity_usd) * 100 : 0
  const matched = pf?.matched_inventory_pct ?? 0
  const vwap = buf.last[sel]?.vwap
  return (
    <Panel title="Wallet" sub={`paper · ${h?.config.paper_starting_capital ?? 100} USDT`} right={<Badge tone="warn">PAPER</Badge>}>
      <div className="flex h-full flex-col gap-2 p-2.5">
        <div>
          <div className="text-[9.5px] uppercase tracking-[0.14em] text-dim">All-time PnL</div>
          <div className={`num text-[30px] font-bold leading-none tracking-tight ${pnl >= 0 ? 'text-buy' : 'text-sell'}`}>{fmtSigned(pnl, 4)}</div>
          <div className="mt-1 text-[10.5px] text-mute">
            <span className={pnl >= 0 ? 'text-buy' : 'text-sell'}>{pnl >= 0 ? '▲' : '▼'} {pnlPct.toFixed(2)}%</span>
            <span className="mx-1.5 text-dim">·</span>avg <span className="num text-ink">{fmtSigned(pf?.avg_trade_pnl_usd ?? 0, 4)}</span>
            <span className="mx-1.5 text-dim">·</span>med <span className="num text-ink">{fmtSigned(pf?.median_trade_pnl_usd ?? 0, 4)}</span>
          </div>
        </div>
        <div className="grid grid-cols-4 gap-2">
          <Stat small label="Equity" value={pf ? fmtUsd(pf.equity_usd) : '—'} />
          <Stat small label="Trades/hr" value={(pf?.trades_per_hour ?? 0).toFixed(1)} />
          <Stat small label="Win rate" value={`${(pf?.win_rate ?? 0).toFixed(1)}%`} tone={(pf?.win_rate ?? 0) >= 50 ? 'buy' : 'warn'} />
          <Stat small label={`VWAP ${short(sel)}`} value={vwap ? fmtPx(vwap) : '—'} />
          <Stat small label="Cash" value={pf ? fmtUsd(pf.cash_usd) : '—'} />
          <Stat small label="Trades" value={pf?.trades_count ?? 0} />
          <Stat small label="Dia" value={`${day >= 0 ? '+' : ''}${day.toFixed(2)}%`} tone={day >= 0 ? 'buy' : 'sell'} />
          <Stat small label="uPnL" value={fmtSigned(pf?.unrealized_pnl_usd ?? 0, 3)} tone={(pf?.unrealized_pnl_usd ?? 0) >= 0 ? 'buy' : 'sell'} />
        </div>
        <div>
          <div className="mb-1 flex justify-between text-[9.5px] uppercase tracking-[0.14em] text-dim">
            <span>Matched inventory</span><span className="num text-buy">{matched.toFixed(2)}%</span>
          </div>
          <div className="h-2 overflow-hidden rounded-[1px] bg-panel2">
            <div className="h-full bg-buy/80" style={{ width: `${Math.min(100, matched)}%` }} />
          </div>
        </div>
      </div>
    </Panel>
  )
}

/**
 * Payoff Bowtie: retorno de cada ida-e-volta (x, %) vs PnL em USD (y).
 * As retas de notional mínimo/máximo formam o "laço"; a assimetria entre
 * o lado ganho (direita) e perda (esquerda) mostra a distribuição de payoff.
 * Linha âmbar: payoff do inventário aberto para choques de -2%..+2%.
 */
export function PayoffBowtie() {
  const v = useTick(800)
  const option = useMemo<EOption>(() => {
    const settled = buf.fills.filter((f) => f.realized_pnl_usd != null).slice(0, 300)
    const pts = settled.map((f) => {
      const pnl = f.realized_pnl_usd ?? 0
      const cost = f.notional_usd - pnl
      return [cost ? (pnl / cost) * 100 : 0, pnl, f.notional_usd]
    })
    const wins = pts.filter((p) => p[1] > 0)
    const losses = pts.filter((p) => p[1] <= 0)
    const nMax = Math.max(10, ...pts.map((p) => p[2]))
    const nMin = Math.min(nMax, ...pts.map((p) => p[2]))
    const inv = buf.portfolio?.positions.reduce((a, p) => a + p.notional_usd, 0) ?? 0
    const X = 2
    const fan = (n: number) => [[-X, (-X / 100) * n], [X, (X / 100) * n]]
    return {
      grid: { left: 40, right: 8, top: 10, bottom: 18 },
      xAxis: { type: 'value', min: -X, max: X, ...axisCommon, axisLabel: { ...axisCommon.axisLabel, formatter: (x: number) => `${x}%` } },
      yAxis: { type: 'value', ...axisCommon, axisLabel: { ...axisCommon.axisLabel, formatter: (y: number) => `$${y.toFixed(2)}` } },
      series: [
        { type: 'line', data: fan(nMax), symbol: 'none', lineStyle: { color: C.line, width: 1 }, areaStyle: { color: 'rgba(79,163,255,0.05)' } },
        { type: 'line', data: fan(nMin), symbol: 'none', lineStyle: { color: C.line, width: 1, type: 'dashed' } },
        { type: 'line', data: [[-X, (-X / 100) * inv], [X, (X / 100) * inv]], symbol: 'none', lineStyle: { color: C.warn, width: 1.5 },
          markLine: { silent: true, symbol: 'none', label: { show: false }, lineStyle: { color: C.dim, type: 'dotted' }, data: [{ xAxis: 0 }, { yAxis: 0 }] } },
        { type: 'scatter', data: wins, symbolSize: 5, itemStyle: { color: C.buy, opacity: 0.85 } },
        { type: 'scatter', data: losses, symbolSize: 5, itemStyle: { color: C.sell, opacity: 0.85 } },
      ],
    }
  }, [v])
  const settled = buf.fills.filter((f) => f.realized_pnl_usd != null)
  const w = settled.filter((f) => (f.realized_pnl_usd ?? 0) > 0).map((f) => f.realized_pnl_usd ?? 0)
  const l = settled.filter((f) => (f.realized_pnl_usd ?? 0) <= 0).map((f) => f.realized_pnl_usd ?? 0)
  const avgW = w.length ? w.reduce((a, b) => a + b, 0) / w.length : 0
  const avgL = l.length ? l.reduce((a, b) => a + b, 0) / l.length : 0
  return (
    <Panel title="Payoff Bowtie" sub="retorno vs pnl por round-trip" right={<span className="text-[9.5px] text-buy">● LIVE</span>}>
      <div className="absolute inset-y-0 left-0 right-[92px]"><EChart option={option} /></div>
      <div className="absolute inset-y-0 right-0 flex w-[92px] flex-col justify-center gap-2 border-l border-line px-2 text-[10px]">
        <div><div className="text-dim">avg win</div><div className="num text-[13px] font-semibold text-buy">{fmtSigned(avgW, 4)}</div></div>
        <div><div className="text-dim">avg loss</div><div className="num text-[13px] font-semibold text-sell">{fmtSigned(avgL, 4)}</div></div>
        <div><div className="text-dim">payoff</div><div className="num text-[13px] font-semibold text-ink">{avgL ? (avgW / Math.abs(avgL)).toFixed(2) : '—'}×</div></div>
        <div className="text-[9px] leading-tight text-dim"><span className="text-warn">—</span> inventário aberto ±2%</div>
      </div>
    </Panel>
  )
}
