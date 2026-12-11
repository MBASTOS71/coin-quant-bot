import { useEffect, useRef, useState } from 'react'
import { Panel } from '../components/Panel'
import { buf, useTick, useUI } from '../lib/store'
import { SYM_COLORS, short } from '../lib/theme'
import type { TorusData } from './TorusScene'

/** Correlação dos retornos 1s do fair (Kalman), últimos ~5 min. */
function correlations(syms: string[]) {
  const rets = syms.map((s) => {
    const p = buf.points[s] ?? []
    const out: number[] = []
    for (let i = Math.max(4, p.length - 1200); i < p.length; i += 4) out.push(Math.log(p[i].fair / p[i - 4].fair))
    return out
  })
  const n = Math.min(...rets.map((r) => r.length))
  const z = rets.map((r) => {
    const x = r.slice(-n)
    const m = x.reduce((a, b) => a + b, 0) / (n || 1)
    const sd = Math.sqrt(x.reduce((a, b) => a + (b - m) ** 2, 0) / (n || 1)) || 1
    return x.map((v) => (v - m) / sd)
  })
  return syms.map((_, i) => syms.map((_, j) => (n ? z[i].reduce((a, v, k) => a + v * z[j][k], 0) / n : 0)))
}

export function Torus() {
  const on = useUI((s) => s.torus)
  const toggle = useUI((s) => s.toggleTorus)
  const v = useTick(2000)
  const el = useRef<HTMLDivElement>(null)
  const scene = useRef<{ update: (d: TorusData) => void; dispose: () => void } | null>(null)
  const [corr, setCorr] = useState<number[][]>([])
  const syms = buf.hello?.symbols ?? []

  useEffect(() => {
    if (!on || !el.current) return
    let dead = false
    import('./TorusScene').then(({ mountTorus }) => {
      if (dead || !el.current) return
      scene.current = mountTorus(el.current)
    })
    return () => { dead = true; scene.current?.dispose(); scene.current = null }
  }, [on])

  useEffect(() => {
    const c = correlations(syms)
    setCorr(c)
    if (!scene.current) return
    const depth = syms.map((s) => {
      const b = buf.books[s]
      if (!b) return 0
      const usd = b.bids.slice(0, 10).reduce((a, l) => a + l.price * l.qty, 0)
      return Math.log10(1 + usd) / 6
    })
    scene.current.update({ syms, corr: c, depth, colors: syms.map((s) => SYM_COLORS[s] ?? '#8A95A8') })
  }, [v, on, syms.length])

  return (
    <Panel title="Neural Shell" sub="correlation torus · retornos 1s do fair" right={
      <button onClick={toggle} className={`rounded-[2px] border px-1.5 text-[9.5px] font-semibold uppercase tracking-wider ${on ? 'border-info text-info' : 'border-line text-mute hover:text-ink'}`}>
        3D {on ? 'ON' : 'OFF'}
      </button>
    }>
      <div ref={el} className="absolute inset-0" />
      {!on && (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 text-[10.5px] text-dim">
          <span>visualização 3D desligada (Three.js só carrega ao ativar)</span>
          <button onClick={toggle} className="rounded-[2px] border border-info/60 px-2 py-0.5 text-info hover:bg-info/10">ativar torus</button>
        </div>
      )}
      <div className="pointer-events-none absolute bottom-1.5 left-2 text-[9.5px]">
        <table className="num">
          <tbody>
            {syms.map((a, i) => (
              <tr key={a}>
                <td className="pr-1.5" style={{ color: SYM_COLORS[a] }}>{short(a)}</td>
                {syms.map((b, j) => {
                  const c = corr[i]?.[j] ?? 0
                  return <td key={b} className={`px-1 text-right ${i === j ? 'text-dim' : c >= 0 ? 'text-buy' : 'text-sell'}`}>{i === j ? '·' : c.toFixed(2)}</td>
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}
