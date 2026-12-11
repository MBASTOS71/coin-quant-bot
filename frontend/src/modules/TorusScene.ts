/**
 * Correlation Torus (Three.js, carregado sob demanda).
 * Pontos numa superfície de toro; cada ativo é um nó, e as arestas entre
 * nós têm cor/espessura pela correlação dos retornos (verde +, coral −).
 * O "ruído" de fios representa a liquidez (profundidade L2) de cada ativo.
 */
import * as THREE from 'three'

export interface TorusData { syms: string[]; corr: number[][]; depth: number[]; colors: string[] }

export function mountTorus(el: HTMLElement) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2))
  el.appendChild(renderer.domElement)
  const scene = new THREE.Scene()
  const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 100)
  camera.position.set(0, 2.2, 5.2)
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
        const a = pts[i], b = pts[j]
        const mid = a.clone().add(b).multiplyScalar(0.5).setY(1.1 * Math.abs(c) + 0.2)
        const curve = new THREE.QuadraticBezierCurve3(a, mid, b)
        const g = new THREE.BufferGeometry().setFromPoints(curve.getPoints(32))
        const mat = new THREE.LineBasicMaterial({ color: c >= 0 ? 0x10d9a0 : 0xff5f57, transparent: true, opacity: 0.25 + 0.75 * Math.abs(c) })
        edges.add(new THREE.Line(g, mat))
      }
    },
    dispose() {
      cancelAnimationFrame(raf)
      ro.disconnect()
      wireGeo.dispose()
      renderer.dispose()
      renderer.domElement.remove()
    },
  }
}
