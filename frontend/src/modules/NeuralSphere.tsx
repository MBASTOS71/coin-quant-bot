import { useEffect, useRef } from 'react'
import { Panel } from '../components/Panel'
import { buf, useTick, useUI, type Scored } from '../lib/store'
import { C, SYM_COLORS, fmtPx, fmtTime, short } from '../lib/theme'
import type { SphereApi } from './NeuralSphereScene'

const ROWS = 11
const PALETTE = ['#F5B841', '#4FA3FF', '#A78BFA', '#10D9A0', '#FF8A65', '#F472B6', '#22D3EE', '#FACC15', '#94A3B8']
const symColor = (s: string, i: number) => SYM_COLORS[s] ?? PALETTE[i % PALETTE.length]
const ACTION = {
  BUY: { label: 'COMPRA', color: C.buy },
  SELL: { label: 'VENDA', color: C.sell },
  FLATTEN: { label: 'SAÍDA', color: C.warn },
  BLOCKED: { label: 'BARRADO', color: C.mute },
} as const
const scoreTone = (s: number) => (s >= 70 ? C.buy : s >= 40 ? C.warn : C.sell)

/** Resultado desde a decisão, em bps, no sentido da decisão (barrado: o que uma compra teria feito). */
function outcome(d: Scored) {
  const mid = buf.tick[d.symbol]?.mid
  if (!mid || !d.price) return null
  const move = (mid / d.price - 1) * 1e4
  return d.action === 'SELL' || d.action === 'FLATTEN' ? -move : move
}

/** Valor da ordem (fill mais próximo da decisão) para mostrar o resultado em dinheiro. */
function notional(d: Scored) {
  if (d.action === 'BLOCKED') return null
  const f = buf.fills.find((x) => x.symbol === d.symbol && Math.abs(x.ts - d.ts) < 8000 && x.kind !== 'SETTLED')
  return f?.notional_usd ?? null
}

function Spark({ d }: { d: Scored }) {
  const pts = (buf.points[d.symbol] ?? [])
  const from = d.ts - 60_000
  let i = pts.length - 1
  while (i > 0 && pts[i - 1].ts >= from) i--
  const win = pts.slice(i)
  const step = Math.max(1, Math.floor(win.length / 48))
  const s = win.filter((_, k) => k % step === 0 || k === win.length - 1)
  if (s.length < 2) return <svg className="h-7 w-full" />
  const lo = Math.min(...s.map((p) => p.mid)), hi = Math.max(...s.map((p) => p.mid))
  const t0 = s[0].ts, t1 = Math.max(s[s.length - 1].ts, t0 + 1)
  const x = (t: number) => ((t - t0) / (t1 - t0)) * 100
  const y = (v: number) => 26 - ((v - lo) / (hi - lo || 1)) * 22
  const res = outcome(d) ?? 0
  const col = d.action === 'BLOCKED' ? C.mute : res >= 0 ? C.buy : C.sell
  const xd = Math.max(0, Math.min(100, x(d.ts)))
  return (
    <svg viewBox="0 0 100 28" preserveAspectRatio="none" className="h-7 w-full">
      <line x1={xd} x2={xd} y1={0} y2={28} stroke={C.warn} strokeWidth={0.6} strokeDasharray="1.5 1.5" vectorEffect="non-scaling-stroke" />
      <polyline points={s.map((p) => `${x(p.ts).toFixed(2)},${y(p.mid).toFixed(2)}`).join(' ')} fill="none" stroke={col} strokeWidth={1.2} vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

function Row({ d, syms }: { d: Scored; syms: string[] }) {
  const a = ACTION[d.action]
  const res = outcome(d)
  const usd = notional(d)
  const ratio = d.threshold > 0 ? d.edge / d.threshold : 0
  const fresh = performance.now() - d.at < 4000
  const resTxt = res == null ? '—'
    : usd != null ? `${res >= 0 ? '+' : '-'}$${Math.abs((usd * res) / 1e4).toFixed(3)}`
    : `${res >= 0 ? '+' : ''}${res.toFixed(1)}bps`
  const resCol = d.action === 'BLOCKED' ? C.mute : res == null ? C.dim : res >= 0 ? C.buy : C.sell
  return (
    <div data-score-id={d.id} data-score-color={a.color} data-score-val={d.score}
      className={`grid h-[46px] grid-cols-[44px_minmax(0,1.5fr)_minmax(0,0.9fr)_minmax(0,1fr)_92px] items-center gap-2 border-b border-line/70 px-2 ${fresh ? 'bg-warn/[0.06]' : ''}`}>
      <div className="num flex h-8 items-center justify-center rounded-[2px] border text-[17px] font-bold"
        style={{ color: scoreTone(d.score), borderColor: `${scoreTone(d.score)}88`, background: `${scoreTone(d.score)}14` }}>
        {d.score}
      </div>
      <div className="min-w-0 leading-tight">
        <div className="flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-wider">
          <span style={{ color: a.color }}>{a.label}</span>
          <span style={{ color: symColor(d.symbol, syms.indexOf(d.symbol)) }}>{short(d.symbol)}</span>
          <span className="num text-dim">{fmtTime(d.ts)}</span>
        </div>
        <div className="num truncate text-[9.5px] text-mute">
          vantagem {d.edge.toFixed(1)}bps / limiar {d.threshold.toFixed(1)} · regras {d.passed}/{d.total} · @ {fmtPx(d.price)}
          {d.failed.length ? <span className="text-sell"> · ✗ {d.failed.join(', ')}</span> : null}
        </div>
      </div>
      {/* barra: vantagem vs limiar (marca = limiar 1x, fim = 2x) */}
      <div className="relative h-2 rounded-[1px] bg-grid">
        <div className="absolute inset-y-0 left-0 rounded-[1px]" style={{ width: `${Math.min(100, ratio * 50)}%`, background: ratio >= 1 ? C.buy : ratio > 0 ? C.warn : C.sell, opacity: 0.85 }} />
        <div className="absolute -inset-y-1 left-1/2 w-px bg-ink/70" />
      </div>
      <Spark d={d} />
      <div className="num text-right text-[12px] font-semibold" style={{ color: resCol }}>
        {resTxt}
        <div className="whitespace-nowrap text-[8.5px] font-normal uppercase tracking-wider text-dim">{d.action === 'BLOCKED' ? 'se comprasse' : 'desde a decisão'}</div>
      </div>
    </div>
  )
}

/**
 * Linha central do painel: Neural Sphere (3D) + Score Ladder, com uma ligação
 * animada da pupila da esfera até cada decisão da escada.
 */
export function NeuralRow() {
  useTick(500)
  const wrap = useRef<HTMLDivElement>(null)
  const el = useRef<HTMLDivElement>(null)
  const svg = useRef<SVGSVGElement>(null)
  const api = useRef<SphereApi | null>(null)
  const on = useUI((s) => s.torus)
  const toggle = useUI((s) => s.toggleTorus)
  const syms = buf.hello?.symbols ?? []
  const rows = buf.scored.slice(0, ROWS)
  const avg = rows.length ? Math.round(rows.reduce((a, d) => a + d.score, 0) / rows.length) : null

  useEffect(() => {
    if (!on || !el.current) return
    let dead = false
    import('./NeuralSphereScene').then(({ mountSphere }) => {
      if (dead || !el.current) return
      api.current = mountSphere(el.current, () => buf.pulses.splice(0))
      api.current.setSymbols(syms, syms.map(symColor))
    })
    return () => { dead = true; api.current?.dispose(); api.current = null }
  }, [on, syms.join(',')])

  // ligações: recalcula as curvas ~20x/s direto no DOM (sem re-render do React)
  useEffect(() => {
    let raf = 0, last = 0
    const loop = (t: number) => {
      raf = requestAnimationFrame(loop)
      if (t - last < 50) return
      last = t
      const w = wrap.current, s = svg.current, e = el.current
      if (!w || !s || !e) return
      const wr = w.getBoundingClientRect()
      const er = e.getBoundingClientRect()
      const p = api.current?.pupil()
      const ox = p ? er.left - wr.left + p.x : er.right - wr.left - 40
      const oy = p ? er.top - wr.top + p.y : er.top - wr.top + er.height / 2
      const rowsEl = w.querySelectorAll<HTMLElement>('[data-score-id]')
      const paths = s.querySelectorAll<SVGPathElement>('path[data-link]')
      rowsEl.forEach((r, i) => {
        const rr = r.getBoundingClientRect()
        const tx = rr.left - wr.left + 2, ty = rr.top - wr.top + rr.height / 2
        const dx = Math.max(60, (tx - ox) * 0.55)
        const spread = (i - (rowsEl.length - 1) / 2) * 6
        const d = `M${ox.toFixed(1)},${(oy + spread).toFixed(1)} C${(ox + dx).toFixed(1)},${(oy + spread).toFixed(1)} ${(tx - dx).toFixed(1)},${ty.toFixed(1)} ${tx.toFixed(1)},${ty.toFixed(1)}`
        for (const path of paths) if (path.dataset.link === r.dataset.scoreId) path.setAttribute('d', d)
      })
    }
    raf = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(raf)
  }, [])

  return (
    <div ref={wrap} className="relative col-span-12 grid h-[600px] grid-cols-12 gap-1.5">
      <div className="col-span-12 h-full lg:col-span-5">
        <Panel title="Neural Sphere" sub={`${syms.length} ativos · cada ligação = uma decisão do robô`} right={
          <button onClick={toggle} className={`rounded-[2px] border px-1.5 text-[9.5px] font-semibold uppercase tracking-wider ${on ? 'border-info text-info' : 'border-line text-mute hover:text-ink'}`}>
            3D {on ? 'ON' : 'OFF'}
          </button>
        }>
          <div ref={el} className="absolute inset-0" />
          <div className="pointer-events-none absolute bottom-2 left-2.5 flex flex-wrap gap-x-2.5 gap-y-0.5 text-[9.5px] uppercase tracking-wider">
            {syms.slice(0, 24).map((s, i) => <span key={s} style={{ color: symColor(s, i) }}>● {short(s)}</span>)}
          </div>
          <div className="pointer-events-none absolute right-2 top-1.5 flex gap-2.5 text-[9.5px] uppercase tracking-wider">
            <span className="text-buy">━ compra</span><span className="text-sell">━ venda</span><span className="text-warn">━ saída</span><span className="text-mute">─ barrado</span>
          </div>
          {!on && (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 text-[10.5px] text-dim">
              <span>visualização 3D desligada (Three.js só carrega ao ativar)</span>
              <button onClick={toggle} className="rounded-[2px] border border-info/60 px-2 py-0.5 text-info hover:bg-info/10">ativar esfera</button>
            </div>
          )}
        </Panel>
      </div>
      <div className="col-span-12 h-full lg:col-span-7">
        <Panel title="Score Ladder" sub="onde cada decisão cai · nota 0-100" right={
          <span className="num text-[10px] text-mute">média {avg ?? '—'} · nota = vantagem 60 + regras 25 + confiança 15</span>
        }>
          <div className="absolute inset-0 overflow-hidden">
            <div className="grid h-6 grid-cols-[44px_minmax(0,1.5fr)_minmax(0,0.9fr)_minmax(0,1fr)_92px] items-center gap-2 border-b border-line px-2 text-[9px] uppercase tracking-[0.12em] text-dim">
              <span>nota</span><span>decisão</span><span>vantagem ÷ limiar</span><span>preço (60s antes → agora)</span><span className="text-right">resultado</span>
            </div>
            {rows.length ? rows.map((d) => <Row key={d.id} d={d} syms={syms} />) : (
              <div className="flex h-[70%] items-center justify-center px-6 text-center text-[11px] text-dim">
                aguardando decisões do robô… ele só age quando a vantagem passa do limiar de custo, então pode levar alguns minutos.
              </div>
            )}
          </div>
        </Panel>
      </div>
      {/* ligações esfera → escada */}
      <svg ref={svg} className="pointer-events-none absolute inset-0 hidden h-full w-full lg:block">
        <defs>
          <filter id="link-glow" x="-20%" y="-20%" width="140%" height="140%">
            <feGaussianBlur stdDeviation="2.2" result="b" /><feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge>
          </filter>
        </defs>
        {rows.map((d, i) => {
          const col = ACTION[d.action].color
          const strong = d.score >= 70
          const fresh = performance.now() - d.at < 4000
          const op = Math.max(0.18, 0.85 - i * 0.06)
          return (
            <g key={d.id}>
              <path data-link={d.id} d="M0,0" fill="none" stroke={strong ? C.warn : col} strokeOpacity={op * 0.55} strokeWidth={strong ? 1.6 : 1}
                pathLength={1} className={fresh ? 'link-draw' : ''} filter={i < 3 ? 'url(#link-glow)' : undefined} />
              <path data-link={d.id} d="M0,0" fill="none" stroke={strong ? '#FFE3A3' : col} strokeOpacity={op} strokeWidth={strong ? 2.4 : 1.6}
                pathLength={1} strokeDasharray="0.025 0.25" className="link-flow" style={{ animationDuration: `${2.4 + i * 0.25}s` }} />
            </g>
          )
        })}
      </svg>
    </div>
  )
}
