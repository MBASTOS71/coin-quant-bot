/**
 * Neural Sphere (Three.js, carregado sob demanda).
 *
 * Milhares de fibras na superfície de uma esfera convergem para uma "pupila"
 * voltada para a direita (onde fica a Score Ladder). Cada ativo é um nó no
 * aro da esfera. A cada ação do robô (compra, venda, sinal barrado) um traço
 * luminoso corre do nó do ativo até a pupila; a ligação até a nota da decisão
 * é desenhada por fora, em SVG (ver NeuralSphere.tsx).
 *
 * Geometria estática (fibras e poeira) é criada uma vez; o custo por quadro é
 * só a rotação e os traços vivos (máx. MAX_LIVE). Roda a ~30 fps.
 */
import * as THREE from 'three'
import type { Pulse } from '../lib/store'

const R = 1.55
const FIBERS = 1300
const SEGS = 22
const LIFE_MS = 2600
const MAX_LIVE = 40
const PULSE_COLOR = { buy: 0x10d9a0, sell: 0xff5f57, reject: 0x8a95a8 } as const
// eixo da pupila: para a frente e um pouco à direita
const AXIS = new THREE.Vector3(0.62, 0.04, 1).normalize()

/** Ponto na esfera em coordenadas (theta a partir do eixo da pupila, phi em volta dele). */
function onSphere(theta: number, phi: number, r: number, out = new THREE.Vector3()) {
  // base ortonormal em volta de AXIS
  const u = new THREE.Vector3(0, 1, 0).cross(AXIS).normalize()
  const v = AXIS.clone().cross(u).normalize()
  const s = Math.sin(theta)
  return out.copy(AXIS).multiplyScalar(Math.cos(theta) * r)
    .addScaledVector(u, s * Math.cos(phi) * r)
    .addScaledVector(v, s * Math.sin(phi) * r)
}

/** Caminho de uma fibra: do ponto (theta0, phi0) até a borda da pupila, afundando nela. */
function fiberPath(theta0: number, phi0: number, twist: number, n = SEGS) {
  const pts: THREE.Vector3[] = []
  for (let i = 0; i <= n; i++) {
    const t = i / n
    const e = 1 - (1 - t) ** 2.2 // acelera perto da pupila: fibras se adensam
    const th = theta0 + (0.17 - theta0) * e
    const ph = phi0 + twist * e
    const sink = t > 0.82 ? ((t - 0.82) / 0.18) ** 1.5 * 0.55 : 0 // mergulha no "buraco"
    const r = R * (1 + 0.025 * Math.sin(phi0 * 7 + t * 9) - sink)
    pts.push(onSphere(th, ph, r))
  }
  return pts
}

export interface SphereApi {
  /** posição (px, relativa ao elemento) da pupila, de onde saem as ligações */
  pupil(): { x: number; y: number } | null
  setSymbols(syms: string[], colors: string[]): void
  dispose(): void
}

export function mountSphere(el: HTMLElement, drain: () => Pulse[]): SphereApi {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2))
  el.appendChild(renderer.domElement)
  const scene = new THREE.Scene()
  const camera = new THREE.PerspectiveCamera(40, 1, 0.1, 100)
  camera.position.set(-0.35, 0.15, 5.6)
  camera.lookAt(0.05, 0, 0)
  const group = new THREE.Group()
  scene.add(group)

  // ---- fibras (estáticas), mais claras perto da pupila
  const fpos = new Float32Array(FIBERS * SEGS * 2 * 3)
  const fcol = new Float32Array(FIBERS * SEGS * 2 * 3)
  const base = new THREE.Color(0xb9c6dc), hot = new THREE.Color(0xf5f8ff)
  const c = new THREE.Color()
  let k = 0
  for (let f = 0; f < FIBERS; f++) {
    const theta0 = 0.55 + Math.acos(1 - 2 * Math.random()) * 0.82 // cobre o resto da esfera
    const phi0 = Math.random() * Math.PI * 2
    const twist = (Math.random() - 0.3) * 1.6
    const pts = fiberPath(Math.min(theta0, Math.PI - 0.05), phi0, twist)
    for (let i = 0; i < SEGS; i++) {
      const a = pts[i], b = pts[i + 1]
      fpos.set([a.x, a.y, a.z, b.x, b.y, b.z], k * 6)
      const t = i / SEGS
      c.copy(base).lerp(hot, t * t).multiplyScalar(0.3 + 0.45 * t * (1 - 0.6 * t))
      fcol.set([c.r, c.g, c.b, c.r, c.g, c.b], k * 6)
      k++
    }
  }
  const fiberGeo = new THREE.BufferGeometry()
  fiberGeo.setAttribute('position', new THREE.BufferAttribute(fpos, 3))
  fiberGeo.setAttribute('color', new THREE.BufferAttribute(fcol, 3))
  const fiberMat = new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.11, blending: THREE.AdditiveBlending, depthWrite: false })
  group.add(new THREE.LineSegments(fiberGeo, fiberMat))

  // ---- poeira na superfície + aglomerados âmbar (só estética)
  const DUST = 2600
  const dpos = new Float32Array(DUST * 3), dcol = new Float32Array(DUST * 3)
  const amber = new THREE.Color(0xf5b841), white = new THREE.Color(0xdfe6f2)
  const clusters = [onSphere(1.9, 2.4, R), onSphere(2.3, 4.6, R), onSphere(1.2, 0.6, R)]
  const p = new THREE.Vector3()
  for (let i = 0; i < DUST; i++) {
    const inCluster = i < 260
    if (inCluster) {
      p.copy(clusters[i % 3]).add(new THREE.Vector3((Math.random() - 0.5) * 0.35, (Math.random() - 0.5) * 0.35, (Math.random() - 0.5) * 0.35)).setLength(R * (1 + Math.random() * 0.04))
    } else {
      onSphere(0.3 + Math.acos(1 - 2 * Math.random()) * 0.9, Math.random() * Math.PI * 2, R * (1 + (Math.random() - 0.5) * 0.05), p)
    }
    dpos.set([p.x, p.y, p.z], i * 3)
    const col = inCluster ? amber : white
    dcol.set([col.r, col.g, col.b], i * 3)
  }
  const dustGeo = new THREE.BufferGeometry()
  dustGeo.setAttribute('position', new THREE.BufferAttribute(dpos, 3))
  dustGeo.setAttribute('color', new THREE.BufferAttribute(dcol, 3))
  const dustMat = new THREE.PointsMaterial({ size: 0.018, vertexColors: true, transparent: true, opacity: 0.75, blending: THREE.AdditiveBlending, depthWrite: false })
  group.add(new THREE.Points(dustGeo, dustMat))

  // ---- pupila: disco escuro + brilho que pisca a cada ação
  const pupil = new THREE.Mesh(new THREE.CircleGeometry(R * Math.sin(0.17) * 0.95, 48),
    new THREE.MeshBasicMaterial({ color: 0x05070b, transparent: true, opacity: 0.92 }))
  pupil.position.copy(AXIS).multiplyScalar(R * Math.cos(0.17) * 0.62)
  pupil.lookAt(AXIS.clone().multiplyScalar(10))
  group.add(pupil)
  const glow = new THREE.Mesh(new THREE.RingGeometry(R * 0.26, R * 0.3, 64),
    new THREE.MeshBasicMaterial({ color: 0xf5b841, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide }))
  glow.position.copy(AXIS).multiplyScalar(R * 0.99)
  glow.lookAt(AXIS.clone().multiplyScalar(10))
  group.add(glow)
  let flash = 0

  // ---- nós dos ativos (aro de trás/esquerda) e traços de ação
  const nodeGroup = new THREE.Group()
  group.add(nodeGroup)
  let symIndex = new Map<string, number>()
  let nodeAngles: number[] = []
  const nodeGeo = new THREE.SphereGeometry(0.045, 12, 12)
  interface Live { line: THREE.Line; head: THREE.Mesh; pts: THREE.Vector3[]; born: number }
  const live: Live[] = []
  const headGeo = new THREE.SphereGeometry(0.035, 10, 10)
  const NODE_THETA = 2.05

  const kill = (l: Live) => {
    group.remove(l.line, l.head)
    l.line.geometry.dispose()
    ;(l.line.material as THREE.Material).dispose()
    ;(l.head.material as THREE.Material).dispose()
  }
  const spawn = (ps: Pulse, now: number) => {
    const i = symIndex.get(ps.symbol)
    if (i === undefined) return
    const pts = fiberPath(NODE_THETA, nodeAngles[i], (Math.random() - 0.5) * 0.8, 40)
    const geo = new THREE.BufferGeometry().setFromPoints(pts)
    geo.setDrawRange(0, 0)
    const color = PULSE_COLOR[ps.kind]
    const line = new THREE.Line(geo, new THREE.LineBasicMaterial({ color, transparent: true, opacity: 1, blending: THREE.AdditiveBlending, depthWrite: false }))
    const head = new THREE.Mesh(headGeo, new THREE.MeshBasicMaterial({ color, transparent: true }))
    head.scale.setScalar(ps.kind === 'reject' ? 0.6 : 1 + Math.min(1.2, Math.log10(1 + ps.usd) / 2))
    head.position.copy(pts[0])
    group.add(line, head)
    live.push({ line, head, pts, born: now })
    while (live.length > MAX_LIVE) kill(live.shift()!)
  }

  const animate = (now: number) => {
    for (const ps of drain()) spawn(ps, now)
    for (let j = live.length - 1; j >= 0; j--) {
      const l = live[j]
      const age = (now - l.born) / LIFE_MS
      if (age >= 1) { kill(l); live.splice(j, 1); continue }
      const grow = Math.min(1, age / 0.4)
      const n = l.pts.length
      const end = Math.max(1, Math.floor(grow * (n - 1)))
      const tail = Math.max(0, end - 14) // traço curto que corre
      l.line.geometry.setDrawRange(tail, end - tail + 1)
      l.head.position.copy(l.pts[end])
      if (grow >= 1 && age < 0.45) flash = 1
      const fade = age < 0.4 ? 1 : 1 - (age - 0.4) / 0.6
      ;(l.line.material as THREE.LineBasicMaterial).opacity = fade
      ;(l.head.material as THREE.MeshBasicMaterial).opacity = fade
    }
    flash *= 0.92
    ;(glow.material as THREE.MeshBasicMaterial).opacity = flash * 0.75
    glow.scale.setScalar(1 + flash * 0.25)
  }

  const resize = () => {
    const w = el.clientWidth, h = el.clientHeight
    renderer.setSize(w, h, false)
    renderer.domElement.style.width = '100%'
    renderer.domElement.style.height = '100%'
    camera.aspect = w / Math.max(h, 1)
    // garante que a esfera inteira caiba (painel estreito ou baixo)
    camera.fov = camera.aspect < 0.95 ? 40 / Math.max(0.55, camera.aspect) : 40
    camera.updateProjectionMatrix()
  }
  const ro = new ResizeObserver(resize)
  ro.observe(el)
  resize()

  let raf = 0
  let last = 0
  const loop = (t: number) => {
    raf = requestAnimationFrame(loop)
    if (t - last < 33) return
    last = t
    // íris girando devagar em volta do eixo da pupila + leve "respiração"
    group.quaternion.setFromAxisAngle(AXIS, t / 16000)
    group.rotateOnWorldAxis(new THREE.Vector3(0, 1, 0), Math.sin(t / 7000) * 0.06)
    fiberMat.opacity = 0.11 + Math.sin(t / 1800) * 0.015
    animate(t)
    renderer.render(scene, camera)
  }
  raf = requestAnimationFrame(loop)

  const tmp = new THREE.Vector3()
  return {
    pupil() {
      const w = el.clientWidth, h = el.clientHeight
      if (!w || !h) return null
      tmp.copy(AXIS).multiplyScalar(R * 0.95)
      group.updateMatrixWorld()
      group.localToWorld(tmp).project(camera)
      return { x: (tmp.x * 0.5 + 0.5) * w, y: (-tmp.y * 0.5 + 0.5) * h }
    },
    setSymbols(syms, colors) {
      nodeGroup.children.forEach((m) => ((m as THREE.Mesh).material as THREE.Material).dispose())
      nodeGroup.clear()
      symIndex = new Map(syms.map((s, i) => [s, i]))
      nodeAngles = syms.map((_, i) => (i / Math.max(1, syms.length)) * Math.PI * 2)
      syms.forEach((_, i) => {
        const m = new THREE.Mesh(nodeGeo, new THREE.MeshBasicMaterial({ color: colors[i] }))
        m.position.copy(onSphere(NODE_THETA, nodeAngles[i], R * 1.01))
        nodeGroup.add(m)
      })
    },
    dispose() {
      cancelAnimationFrame(raf)
      ro.disconnect()
      live.splice(0).forEach(kill)
      nodeGroup.children.forEach((m) => ((m as THREE.Mesh).material as THREE.Material).dispose())
      ;[fiberGeo, dustGeo, nodeGeo, headGeo, pupil.geometry, glow.geometry].forEach((g) => g.dispose())
      ;[fiberMat, dustMat, pupil.material as THREE.Material, glow.material as THREE.Material].forEach((m) => m.dispose())
      renderer.dispose()
      renderer.domElement.remove()
    },
  }
}
