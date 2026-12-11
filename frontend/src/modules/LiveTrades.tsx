import { Badge, Panel } from '../components/Panel'
import { buf, fillVwap, useTick } from '../lib/store'
import { fmtPx, fmtSigned, fmtTime, fmtUsd, short } from '../lib/theme'

const TONE = { BUY: 'buy', SELL: 'sell', SETTLED: 'warn', HEDGED: 'info' } as const

export function LiveTrades() {
  useTick(400)
  const fills = buf.fills.slice(0, 60)
  const vw: Record<string, ReturnType<typeof fillVwap>> = {}
  for (const f of fills) vw[f.symbol] ??= fillVwap(f.symbol)
  const counts = { BUY: 0, SELL: 0, SETTLED: 0, HEDGED: 0 }
  for (const f of buf.fills) counts[f.kind]++
  return (
    <Panel title="Live Trades" sub="spot · paper fills" right={
      <span className="flex gap-1">
        {(Object.keys(counts) as (keyof typeof counts)[]).map((k) => <Badge key={k} tone={TONE[k]}>{k} {counts[k]}</Badge>)}
      </span>
    }>
      <div className="absolute inset-0 overflow-y-auto">
        <table className="w-full text-[10.5px]">
          <thead className="sticky top-0 bg-panel text-[9px] uppercase tracking-[0.12em] text-dim">
            <tr className="border-b border-line">
              <th className="px-2 py-1 text-left font-normal">tipo</th>
              <th className="px-1 text-left font-normal">token</th>
              <th className="px-1 text-left font-normal">ordem</th>
              <th className="px-1 text-right font-normal">preço</th>
              <th className="px-1 text-right font-normal">qtd</th>
              <th className="px-1 text-right font-normal">valor</th>
              <th className="px-1 text-right font-normal" title="VWAP dos fills do ativo no mesmo lado">vwap fill</th>
              <th className="px-1 text-right font-normal">slip/pnl</th>
              <th className="px-2 text-right font-normal">utc</th>
            </tr>
          </thead>
          <tbody>
            {fills.map((f) => {
              const vwap = f.side === 'BUY' ? vw[f.symbol].buy : vw[f.symbol].sell
              const settled = f.kind === 'SETTLED'
              const pnl = f.realized_pnl_usd ?? 0
              return (
                <tr key={`${f.order_id}-${f.kind}-${f.ts}`} className={`border-b border-line/60 ${settled ? 'bg-warn/[0.04]' : ''} ${Date.now() - f.ts < 1500 ? 'flash' : ''}`}>
                  <td className="px-2 py-[3px]"><Badge tone={TONE[f.kind]}>{f.kind}</Badge></td>
                  <td className="px-1 font-semibold text-ink">{short(f.symbol)}</td>
                  <td className="px-1 text-dim">{f.order_id}</td>
                  <td className="num px-1 text-right text-ink">{fmtPx(f.price)}</td>
                  <td className="num px-1 text-right text-mute">{f.qty < 1 ? f.qty.toFixed(6) : f.qty.toFixed(3)}</td>
                  <td className="num px-1 text-right text-ink">{fmtUsd(f.notional_usd)}</td>
                  <td className="num px-1 text-right text-mute">{vwap ? fmtPx(vwap) : '—'}</td>
                  <td className={`num px-1 text-right ${settled ? (pnl >= 0 ? 'text-buy' : 'text-sell') : 'text-mute'}`}>
                    {settled ? fmtSigned(pnl, 4) : `${(f.slippage_bps ?? 0).toFixed(1)}bps`}
                  </td>
                  <td className="num px-2 text-right text-dim">{fmtTime(f.ts)}</td>
                </tr>
              )
            })}
            {!fills.length && <tr><td colSpan={9} className="px-2 py-6 text-center text-dim">aguardando fills (edge ≥ 2× custo)…</td></tr>}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}
