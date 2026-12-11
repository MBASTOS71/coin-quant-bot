import { useEffect, useState } from 'react'
import { Badge } from '../components/Panel'
import { setKillSwitch } from '../lib/ws'
import { buf, useTick, useUI } from '../lib/store'
import { pct, fmtPct, fmtPx, fmtUsd, quoteOf, short } from '../lib/theme'

function Clock() {
  const [t, setT] = useState(() => new Date())
  useEffect(() => { const i = setInterval(() => setT(new Date()), 1000); return () => clearInterval(i) }, [])
  return <span className="num">{t.toISOString().slice(11, 19)}</span>
}

function KillSwitch() {
  const risk = buf.risk
  const kill = !!risk?.kill_switch
  const [asking, setAsking] = useState(false)
  const [token, setToken] = useState('')
  const [err, setErr] = useState<string | null>(null)
  if (asking) {
    return (
      <form className="mt-0.5 flex items-center gap-1" onSubmit={async (e) => {
        e.preventDefault()
        const r = await setKillSwitch(false, token)
        setErr(r); if (!r) { setAsking(false); setToken('') }
      }}>
        <input autoFocus value={token} onChange={(e) => setToken(e.target.value)} placeholder="KILL_RESUME_TOKEN"
          className="h-[17px] w-32 rounded-[2px] border border-line bg-bg px-1 text-[9.5px] text-ink outline-none focus:border-warn" />
        <button className="rounded-[2px] border border-warn px-1 text-[9.5px] text-warn">OK</button>
        <button type="button" onClick={() => setAsking(false)} className="text-[9.5px] text-dim">×</button>
        {err && <span className="text-[9.5px] text-sell">{err}</span>}
      </form>
    )
  }
  return (
    <button
      onClick={async () => { if (kill) { if (useUI.getState().source === 'mock') await setKillSwitch(false); else setAsking(true) } else setErr(await setKillSwitch(true)) }}
      className={`mt-0.5 rounded-[2px] border px-1.5 text-[9.5px] font-semibold uppercase tracking-wider ${kill ? 'border-sell bg-sell/20 text-sell' : 'border-line text-mute hover:border-sell hover:text-sell'}`}
      title={risk?.kill_reason ?? err ?? 'Para todo envio de ordens (POST /risk/kill)'}
    >
      {kill ? '■ KILL SWITCH ATIVO' : 'KILL SWITCH'}
    </button>
  )
}

export function TopBar() {
  useTick(300)
  const { connected, source, selected, select } = useUI()
  const h = buf.hello
  const c = h?.config
  const pf = buf.portfolio
  const live = h?.mode === 'LIVE' && h.dry_run === false
  return (
    <div className="flex h-14 shrink-0 items-center gap-5 border-b border-line bg-[#0D1118] px-3">
      <div className="flex items-center gap-2.5">
        <div className="grid h-8 w-8 place-items-center rounded-[3px] bg-info/90 text-[13px] font-bold text-bg">CQ</div>
        <div className="leading-tight">
          <div className="flex items-center gap-2 text-[13px] font-semibold tracking-wide text-ink">
            coin-quant-bot <span className="text-dim">//</span> <span className="text-info">KALMAN EDGE · SPOT COMPOUNDER</span>
          </div>
          <div className="flex items-center gap-1.5 text-[9.5px] uppercase tracking-[0.14em] text-dim">
            <span>{c?.exchange ?? 'binance'} {c?.market_type ?? 'spot'}</span>·<span>edge ≥ {c?.edge_cost_multiplier ?? 2}× (fee+slip)</span>·
            <span>hedge {c?.hedge_enabled ? 'on' : 'off'}</span>·<span>compounding {c?.compounding === false ? 'off' : 'on'}</span>
          </div>
        </div>
        <div className="ml-1 flex items-center gap-1.5">
          {live ? <Badge tone="sell">● LIVE</Badge> : <Badge tone="warn">● PAPER</Badge>}
          <Badge tone={h?.dry_run === false ? 'sell' : 'buy'}>DRY_RUN={String(h?.dry_run ?? true)}</Badge>
          <Badge tone={connected ? (source === 'mock' ? 'info' : 'buy') : 'sell'}>{connected ? (source === 'mock' ? 'MOCK FEED' : 'WS LIVE') : 'OFFLINE'}</Badge>
        </div>
      </div>

      <div className="ml-auto flex items-center gap-4">
        {(h?.symbols ?? []).map((s) => {
          const t = buf.last[s]
          const arr = buf.points[s]
          const ref = arr && arr.length > 240 ? arr[arr.length - 240].mid : arr?.[0]?.mid
          const chg = t && ref ? ((t.mid - ref) / ref) * 100 : 0
          return (
            <button key={s} onClick={() => select(s)} className={`text-left leading-tight ${selected === s ? 'opacity-100' : 'opacity-60 hover:opacity-100'}`}>
              <div className="flex items-center gap-1 text-[9.5px] uppercase tracking-[0.14em] text-dim">
                {short(s)} {selected === s && <span className="rounded-[2px] bg-info/20 px-1 text-info">SEL</span>}
              </div>
              <div className="num text-[13px] font-semibold text-ink">{t ? fmtPx(t.mid) : '—'}
                <span className={`ml-1 text-[10px] ${chg >= 0 ? 'text-buy' : 'text-sell'}`}>{chg >= 0 ? '+' : ''}{chg.toFixed(2)}%</span>
              </div>
            </button>
          )
        })}
        <div className="h-8 w-px bg-line" />
        <Kpi label="Equity" value={pf ? fmtUsd(pf.equity_usd) : '—'} />
        <Kpi label="Matched Inv" value={pf ? fmtPct(pct(pf.matched_inventory_pct)) : '—'} tone="buy" />
        <Kpi label="Pos Imbalance" value={pf ? fmtPct(pct(pf.position_imbalance_pct)) : '—'} tone={pf && pct(pf.position_imbalance_pct) > 60 ? 'warn' : undefined} />
        <div className="h-8 w-px bg-line" />
        <div className="text-right leading-tight">
          <div className="text-[15px] font-semibold text-ink"><Clock /> <span className="text-[10px] text-dim">UTC</span></div>
          <KillSwitch />
        </div>
      </div>
    </div>
  )
}

function Kpi({ label, value, tone }: { label: string; value: string; tone?: 'buy' | 'warn' }) {
  return (
    <div className="leading-tight">
      <div className="text-[9.5px] uppercase tracking-[0.14em] text-dim">{label}</div>
      <div className={`num text-[13px] font-semibold ${tone === 'buy' ? 'text-buy' : tone === 'warn' ? 'text-warn' : 'text-ink'}`}>{value}</div>
    </div>
  )
}

export function Ticker() {
  useTick(3000)
  const h = buf.hello
  const c = h?.config
  const rules = c ? [
    `MODO ${h.mode} · DRY_RUN=${h.dry_run}`,
    `EDGE ≥ ${c.edge_cost_multiplier ?? 2}× (FEE ${c.taker_fee_bps ?? 10}bps + SLIPPAGE)`,
    `MÁX ${pct(c.max_position_pct).toFixed(0)}% DO CAPITAL POR POSIÇÃO`,
    `KILL SWITCH PERDA DIÁRIA ${pct(c.max_daily_loss_pct).toFixed(1)}%`,
    `SLIPPAGE MÁX ${c.max_slippage_bps ?? 10}bps`,
    `MIN NOTIONAL ${c.min_notional_usd ?? 10} ${quoteOf(h.symbols)}`,
    `HEDGE ${c.hedge_enabled ? 'LIGADO' : 'DESLIGADO'}`,
    `COMPOUNDING ${c.compounding === false ? 'OFF' : 'ON'} · BANCA ${c.paper_starting_capital ?? 100} ${quoteOf(h.symbols)}`,
    `FILTRO DE SESSÃO ${c.session_filter_enabled ? `ON ${c.session_hours_utc}` : 'OFF (24/7)'}`,
  ] : ['AGUARDANDO HELLO DO SERVIDOR']
  const fills = buf.fills.filter((f) => f.kind !== 'SETTLED').slice(0, 10).map((f) =>
    `${f.side} ${short(f.symbol)} @ ${fmtPx(f.price)} · ${fmtUsd(f.notional_usd)}`)
  const items = [...rules, ...fills]
  const row = items.map((t, i) => (
    <span key={i} className="mx-4 whitespace-nowrap">
      <span className={t.startsWith('BUY') ? 'text-buy' : t.startsWith('SELL') ? 'text-sell' : 'text-mute'}>{t}</span>
      <span className="ml-8 text-dim">◆</span>
    </span>
  ))
  return (
    <div className="flex h-6 shrink-0 items-center overflow-hidden border-b border-line bg-[#0D1118] text-[10.5px] uppercase tracking-[0.1em]">
      <div className="z-10 flex h-full items-center gap-1.5 bg-sell px-2.5 font-bold text-bg">● LIVE FEED</div>
      <div className="relative flex-1 overflow-hidden">
        <div className="marquee flex w-max">{row}{row}</div>
      </div>
    </div>
  )
}
