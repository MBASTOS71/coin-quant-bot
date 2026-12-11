/**
 * Correlation Torus (Three.js, carregado sob demanda).
 * Pontos numa superfície de toro; cada ativo é um nó, e as arestas entre
 * nós têm cor/espessura pela correlação dos retornos (verde +, coral −).
 * O "ruído" de fios representa a liquidez (profundidade L2) de cada ativo.
 *
 * Ações do robô: cada compra/venda (fill) e cada sinal barrado pelo risco
 * dispara uma linha animada do nó do ativo até a esfera central (carteira):
 * verde = compra, coral = venda, cinza fino = rejeitado. A espessura cresce
 * com o valor da ordem, a linha "corre" até o centro e some em ~3,5 s.
 * No máximo MAX_LIVE linhas vivas, para não pesar.
 */
import * as THREE from 'three'

export interface TorusData { syms: string[]; corr: number[][]; depth: number[]; colors: string[] }
export interface ScenePulse { symbol: string; kind: 'buy' | 'sell' | 'reject'; usd: number; edge: number; at: number }

const PULSE_COLOR = { buy: 0x10d9a0, sell: 0xff5f57, reject: 0x8a95a8 } as const
const LIFE_MS = 3500
const GROW = 0.35 // fração da vida em que a linha "corre" até o centro
const MAX_LIVE = 40

export function mountTorus(el: HTMLElement, drain: () => ScenePulse[] = () => []) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2))
  el.appendChild(renderer.domElement)
  const scene = new THREE.Scene()
  const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 100)
  camera.position.set(0, 1.9, 4.6) // mais perto: o torus ocupa o painel
  camera.lookAt(0, 0, 0)
  const group = new THREE.Group()
  scene.add(group)

  const R = 1.6, r = 0.62
  const torusPt = (u: number, v: number) => new THREE.Vector3((R + r * Math.cos(v)) * Math.cos(u), r * Math.sin(v), (R + r * Math.cos(v)) * Math.sin(u))

  // malha de fios (estática)
  const N = 1400
  const pos = new Float32Array(N * 2 * 3)
  for (let i = 0; i < N; i++) {
    const u = Math.random() * Math.PI * 2, v = Math.random() * Math.PI * 2
    const a = torusPt(u, v), b = torusPt(u + (Math.random() - 0.5) * 0.5, v + (Math.random() - 0.5) * 1.2)
    pos.set([a.x, a.y, a.z, b.x, b.y, b.z], i * 6)
  }
  const wireGeo = new THREE.BufferGeometry()
  wireGeo.setAttribute('position', new THREE.BufferAttribute(pos, 3))
  const wire = new THREE.LineSegments(wireGeo, new THREE.LineBasicMaterial({ color: 0x8a95a8, transparent: true, opacity: 0.16 }))
  group.add(wire)

  const nodes: THREE.Mesh[] = []
  const edges = new THREE.Group()
  group.add(edges)

  // ---- carteira (centro) e linhas de ação
  const wallet = new THREE.Mesh(new THREE.SphereGeometry(0.13, 24, 24),
    new THREE.MeshBasicMaterial({ color: 0x4fa3ff, transparent: true, opacity: 0.85 }))
  group.add(wallet)
  const halo = new THREE.Mesh(new THREE.SphereGeometry(0.2, 24, 24),
    new THREE.MeshBasicMaterial({ color: 0x4fa3ff, transparent: true, opacity: 0.12 }))
  group.add(halo)
  const actions = new THREE.Group()
  group.add(actions)
  const headGeo = new THREE.SphereGeometry(0.04, 10, 10)
  let symIndex = new Map<string, number>()
  let nodePts: THREE.Vector3[] = []
  let flash = 0
  interface Live { tube: THREE.Mesh; head: THREE.Mesh; curve: THREE.QuadraticBezierCurve3; born: number; total: number }
  const live: Live[] = []

  const kill = (l: Live) => {
    actions.remove(l.tube, l.head)
    l.tube.geometry.dispose()
    ;(l.tube.material as THREE.Material).dispose()
    ;(l.head.material as THREE.Material).dispose()
  }

  const spawn = (p: ScenePulse, now: number) => {
    const i = symIndex.get(p.symbol)
    if (i === undefined || !nodePts[i]) return
    const a = nodePts[i].clone(), b = new THREE.Vector3(0, 0, 0)
    const lift = p.kind === 'buy' ? 1 : p.kind === 'sell' ? -1 : 0.3
    const mid = a.clone().multiplyScalar(0.5).setY(lift * (0.5 + Math.random() * 0.5))
    const curve = new THREE.QuadraticBezierCurve3(a, mid, b)
    const size = p.kind === 'reject' ? 0.006 : 0.012 + 0.035 * Math.min(1, Math.log10(1 + Math.max(0, p.usd)) / 3)
    const geo = new THREE.TubeGeometry(curve, 48, size, 6, false)
    const total = geo.index ? geo.index.count : 0
    geo.setDrawRange(0, 0)
    const color = PULSE_COLOR[p.kind]
    const tube = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color, transparent: true, opacity: p.kind === 'reject' ? 0.45 : 0.95 }))
    const head = new THREE.Mesh(headGeo, new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 1 }))
    head.scale.setScalar(p.kind === 'reject' ? 0.5 : 1)
    head.position.copy(a)
    actions.add(tube, head)
    live.push({ tube, head, curve, born: now, total })
    while (live.length > MAX_LIVE) kill(live.shift()!)
  }

  const animate = (now: number) => {
    for (const p of drain()) spawn(p, now)
    for (let k = live.length - 1; k >= 0; k--) {
      const l = live[k]
      const age = (now - l.born) / LIFE_MS
      if (age >= 1) { kill(l); live.splice(k, 1); continue }
      const grow = Math.min(1, age / GROW)
      l.tube.geometry.setDrawRange(0, Math.floor((l.total * grow) / 3) * 3)
      l.head.position.copy(l.curve.getPoint(grow))
      if (grow >= 1 && age - GROW < 0.05) flash = 1
      const fade = age < GROW ? 1 : 1 - (age - GROW) / (1 - GROW)
      const tm = l.tube.material as THREE.MeshBasicMaterial
      tm.opacity = (tm.color.getHex() === PULSE_COLOR.reject ? 0.45 : 0.95) * fade
      ;(l.head.material as THREE.MeshBasicMaterial).opacity = grow < 1 ? 1 : fade * 0.6
    }
    flash *= 0.9
    halo.scale.setScalar(1 + flash * 0.8)
    ;(halo.material as THREE.MeshBasicMaterial).opacity = 0.12 + flash * 0.35
  }

  const resize = () => {
    const w = el.clientWidth, h = el.clientHeight
    renderer.setSize(w, h, false)
    renderer.domElement.style.width = '100%'
    renderer.domElement.style.height = '100%'
    camera.aspect = w / Math.max(h, 1)
    camera.updateProjectionMatrix()
  }
  const ro = new ResizeObserver(resize)
  ro.observe(el)
  resize()

  let raf = 0
  let last = performance.now()
  const loop = (t: number) => {
    raf = requestAnimationFrame(loop)
    if (t - last < 33) return // ~30 fps é suficiente, poupa CPU/GPU
    group.rotation.y += 0.0035 * ((t - last) / 16)
    group.rotation.x = 0.35 + Math.sin(t / 6000) * 0.08
    last = t
    animate(t)
    renderer.render(scene, camera)
  }
  raf = requestAnimationFrame(loop)

  return {
    update(d: TorusData) {
      const n = d.syms.length
      while (nodes.length < n) {
        const m = new THREE.Mesh(new THREE.SphereGeometry(0.075, 16, 16), new THREE.MeshBasicMaterial())
        nodes.push(m); group.add(m)
      }
      const pts = d.syms.map((_, i) => torusPt((i / n) * Math.PI * 2, Math.PI / 2))
      nodePts = pts
      symIndex = new Map(d.syms.map((s, i) => [s, i]))
      nodes.forEach((m, i) => {
        m.position.copy(pts[i])
        ;(m.material as THREE.MeshBasicMaterial).color.set(d.colors[i])
        const s = 0.7 + Math.min(1.5, d.depth[i] || 0)
        m.scale.setScalar(s)
      })
      edges.children.forEach((c) => { const l = c as THREE.Line; l.geometry.dispose(); (l.material as THREE.Material).dispose() })
      edges.clear()
      for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
        const c = d.corr[i]?.[j] ?? 0
        // com muitos ativos, só as correlações fortes, para as linhas de ação aparecerem
        if (n > 8 && Math.abs(c) < 0.35) continue
        const a = pts[i], b = pts[j]
        const mid = a.clone().add(b).multiplyScalar(0.5).setY(1.1 * Math.abs(c) + 0.2)
        const curve = new THREE.QuadraticBezierCurve3(a, mid, b)
        const g = new THREE.BufferGeometry().setFromPoints(curve.getPoints(32))
        const mat = new THREE.LineBasicMaterial({ color: c >= 0 ? 0x10d9a0 : 0xff5f57, transparent: true, opacity: (n > 8 ? 0.1 : 0.25) + (n > 8 ? 0.35 : 0.75) * Math.abs(c) })
        edges.add(new THREE.Line(g, mat))
      }
    },
    dispose() {
      cancelAnimationFrame(raf)
      ro.disconnect()
      live.splice(0).forEach(kill)
      headGeo.dispose()
      wireGeo.dispose()
      renderer.dispose()
      renderer.domElement.remove()
    },
  }
}
