import { useMemo } from 'react'
import { Badge, Panel, Stat } from '../components/Panel'
import { EChart, axisCommon, type EOption } from '../components/EChart'
import { buf, fillVwap, useTick, useUI } from '../lib/store'
import { C, fmtPx, fmtSigned, fmtUsd, pct, quoteOf, short } from '../lib/theme'

export function WalletPnL() {
  useTick(400)
  const pf = buf.portfolio
  const h = buf.hello
  const sel = useUI((s) => s.selected)
  const pnl = pf ? pf.equity_usd - pf.starting_equity_usd : 0
  const pnlPct = pf ? (pnl / pf.starting_equity_usd) * 100 : 0
  const day = pf ? ((pf.equity_usd - pf.day_start_equity_usd) / pf.day_start_equity_usd) * 100 : 0
  const matched = pct(pf?.matched_inventory_pct)
  const fv = fillVwap(sel)
  const wr = pct(pf?.win_rate)
  return (
    <Panel title="Wallet" sub={`paper · ${h?.config.paper_starting_capital ?? 100} ${quoteOf(h?.symbols)}`} right={<Badge tone="warn">PAPER</Badge>}>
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
          <Stat small label="Win rate" value={`${wr.toFixed(1)}%`} tone={wr >= 50 ? 'buy' : 'warn'} />
          <Stat small label={`VWAP buy ${short(sel)}`} value={fv.buy ? fmtPx(fv.buy) : '—'} tone="buy" />
          <Stat small label={`VWAP sell ${short(sel)}`} value={fv.sell ? fmtPx(fv.sell) : '—'} tone="sell" />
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
 * Payoff Bowtie (tópico `analytics.bowtie`): movimento do subjacente durante a
 * posição (x, bps) vs retorno líquido do trade (y, bps), com banda p10–p90 e
 * mediana por bin. Asa esquerda = perda absorvida pela exposição comprada,
 * asa direita = ganho capturado; a assimetria é o que interessa.
 */
export function PayoffBowtie() {
  const v = useTick(1000)
  const option = useMemo<EOption>(() => {
    const bt = buf.analytics?.bowtie
    const pts = bt?.points ?? []
    const bins = bt?.bins ?? []
    const wins = pts.filter((p) => p.y > 0).map((p) => [p.x, p.y])
    const losses = pts.filter((p) => p.y <= 0).map((p) => [p.x, p.y])
    return {
      grid: { left: 40, right: 8, top: 10, bottom: 18 },
      xAxis: { type: 'value', scale: true, ...axisCommon, axisLabel: { ...axisCommon.axisLabel, formatter: (x: number) => `${x.toFixed(0)}` } },
      yAxis: { type: 'value', scale: true, ...axisCommon, axisLabel: { ...axisCommon.axisLabel, formatter: (y: number) => `${y.toFixed(0)}` } },
      series: [
        { type: 'line', data: bins.map((b) => [b.x_mid, b.p10]), symbol: 'none', lineStyle: { width: 0 }, stack: 'band' },
        { type: 'line', data: bins.map((b) => [b.x_mid, b.p90 - b.p10]), symbol: 'none', lineStyle: { width: 0 }, stack: 'band', areaStyle: { color: 'rgba(79,163,255,0.12)' } },
        { type: 'line', data: bins.map((b) => [b.x_mid, b.p50]), symbol: 'none', smooth: 0.3, lineStyle: { color: C.warn, width: 1.5 },
          markLine: { silent: true, symbol: 'none', label: { show: false }, lineStyle: { color: C.dim, type: 'dotted' }, data: [{ xAxis: 0 }, { yAxis: 0 }] } },
        { type: 'scatter', data: wins, symbolSize: 4, itemStyle: { color: C.buy, opacity: 0.8 } },
        { type: 'scatter', data: losses, symbolSize: 4, itemStyle: { color: C.sell, opacity: 0.8 } },
      ],
    }
  }, [v])
  const a = buf.analytics
  const perf = a?.performance
  const asym = a?.bowtie?.asymmetry
  return (
    <Panel title="Payoff Bowtie" sub="mov. subjacente × retorno (bps)" right={<span className="text-[9.5px] text-buy">● LIVE</span>}>
      <div className="absolute inset-y-0 left-0 right-[92px]"><EChart option={option} /></div>
      {!a?.bowtie?.points.length && <div className="absolute inset-y-0 left-0 right-[92px] grid place-items-center text-[10px] text-dim">aguardando analytics.bowtie…</div>}
      <div className="absolute inset-y-0 right-0 flex w-[92px] flex-col justify-center gap-1 border-l border-line px-2 text-[10px]">
        <div><div className="text-dim">avg win</div><div className="num text-[13px] font-semibold text-buy">{fmtSigned(perf?.avg_win ?? 0, 4)}</div></div>
        <div><div className="text-dim">avg loss</div><div className="num text-[13px] font-semibold text-sell">{fmtSigned(perf?.avg_loss ?? 0, 4)}</div></div>
        <div><div className="text-dim">profit factor</div><div className="num text-[13px] font-semibold text-ink">{perf?.profit_factor != null ? perf.profit_factor.toFixed(2) : '—'}</div></div>
        <div><div className="text-dim">assimetria</div><div className={`num text-[13px] font-semibold ${(asym ?? 0) >= 0 ? 'text-buy' : 'text-sell'}`}>{asym != null ? `${asym >= 0 ? '+' : ''}${asym.toFixed(1)}bps` : '—'}</div></div>
      </div>
    </Panel>
  )
}
