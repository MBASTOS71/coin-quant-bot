import { useMemo } from 'react'
import { Panel } from '../components/Panel'
import { EChart, axisCommon, type EOption } from '../components/EChart'
import { buf, useTick, useUI } from '../lib/store'
import { C, asPct, fmtPx, short } from '../lib/theme'

/** Caminha o livro para um notional em USDT; devolve preço médio e slippage vs melhor ask. */
function walk(levels: { price: number; qty: number }[], notional: number) {
  let rem = notional, cost = 0, qty = 0
  for (const l of levels) {
    const v = l.price * l.qty
    const take = Math.min(rem, v)
    cost += take; qty += take / l.price; rem -= take
    if (rem <= 0) break
  }
  const avg = qty ? cost / qty : 0
  return { avg, slip: levels[0] && avg ? ((avg - levels[0].price) / levels[0].price) * 1e4 : 0, filled: rem <= 0 }
}

/** Where a buy lands · Ask Curve: profundidade acumulada (USD) e onde nossas compras entram. */
export function AskCurve() {
  const v = useTick(500)
  const sel = useUI((s) => s.selected)
  const book = buf.books[sel]
  const last = buf.last[sel]
  const eq = buf.portfolio?.equity_usd ?? 100
  const size = eq * (asPct(buf.hello?.config.max_position_pct ?? 0.2) / 100)
  const w = book ? walk(book.asks, size) : null
  const option = useMemo<EOption>(() => {
    if (!book) return {}
    let cb = 0, ca = 0
    const bids = book.bids.map((l) => [l.price, (cb += l.price * l.qty)]).reverse()
    const asks = book.asks.map((l) => [l.price, (ca += l.price * l.qty)])
    const buys = buf.fills.filter((f) => f.symbol === sel && f.side === 'BUY' && f.kind === 'BUY').slice(0, 20)
      .filter((f) => f.price >= book.bids[book.bids.length - 1].price && f.price <= book.asks[book.asks.length - 1].price)
      .map((f) => [f.price, f.notional_usd])
    return {
      grid: { left: 46, right: 10, top: 14, bottom: 20 },
      xAxis: { type: 'value', scale: true, ...axisCommon, splitLine: { show: false }, axisLabel: { ...axisCommon.axisLabel, formatter: (x: number) => fmtPx(x) } },
      yAxis: { type: 'value', ...axisCommon, axisLabel: { ...axisCommon.axisLabel, formatter: (y: number) => (y >= 1e6 ? `$${(y / 1e6).toFixed(1)}M` : y >= 1e3 ? `$${(y / 1e3).toFixed(0)}k` : `$${y.toFixed(0)}`) } },
      series: [
        { type: 'line', step: 'end', data: bids, symbol: 'none', lineStyle: { color: C.buy, width: 1.2 }, areaStyle: { color: 'rgba(16,217,160,0.12)' } },
        { type: 'line', step: 'start', data: asks, symbol: 'none', lineStyle: { color: C.info, width: 1.5 }, areaStyle: { color: 'rgba(79,163,255,0.10)' },
          markLine: last ? { silent: true, symbol: 'none', lineStyle: { color: C.warn, type: 'dashed' }, label: { color: C.warn, fontSize: 9, formatter: 'fair' }, data: [{ xAxis: last.fair }] } : undefined },
        { type: 'scatter', data: buys, symbolSize: 7, itemStyle: { color: C.buy, borderColor: '#0B0E14', borderWidth: 1 } },
      ],
    }
  }, [v, sel])
  return (
    <Panel title="Where a buy lands" sub={`${short(sel)} · ask curve · L2 top ${book?.asks.length ?? 20}`}>
      <div className="absolute left-12 top-1 z-10 flex gap-3 text-[9.5px] text-dim">
        <span>ordem {size.toFixed(2)} USDT</span>
        <span>avg <span className="num text-ink">{w?.avg ? fmtPx(w.avg) : '—'}</span></span>
        <span>slip <span className={`num ${w && w.slip > (buf.hello?.config.max_slippage_bps ?? 10) ? 'text-sell' : 'text-buy'}`}>{w ? w.slip.toFixed(2) : '—'}bps</span></span>
        <span>spread <span className="num text-ink">{last ? (((last.ask - last.bid) / last.mid) * 1e4).toFixed(2) : '—'}bps</span></span>
      </div>
      <EChart option={option} />
    </Panel>
  )
}
