import { SCHEMA_VERSION, type WsEnvelope } from './schema'
import { apply, useUI } from './store'

/**
 * Cliente WS (docs/ws-protocol.md) com batching por requestAnimationFrame:
 * envelopes chegam a qualquer taxa, mas a store só é atualizada 1x por frame.
 *
 * - VITE_WS_URL=mock, ou ?mock na URL: simulador embutido no navegador.
 * - ?ws=ws://host:8000/ws sobrescreve a URL.
 * - Se o backend não responder em 3 tentativas, cai para o simulador
 *   (desligue com ?nofallback).
 */
let queue: WsEnvelope[] = []
let raf = 0
let mock: { setKill: (on: boolean, reason?: string) => void } | null = null

const params = new URLSearchParams(location.search)
const API = params.get('api') ?? import.meta.env.VITE_API_URL ?? `${location.protocol}//${location.hostname}:8000`

function enqueue(m: WsEnvelope) {
  queue.push(m)
  if (!raf) raf = requestAnimationFrame(flush)
}
function flush() {
  raf = 0
  const q = queue
  queue = []
  for (const m of q) apply(m)
  if (q.length) useUI.getState().bump()
}

/** Kill switch via REST (POST /risk/kill, /risk/resume), conforme o protocolo. */
export async function setKillSwitch(on: boolean, token?: string): Promise<string | null> {
  if (mock) { mock.setKill(on, 'manual (dashboard)'); return null }
  try {
    const r = await fetch(`${API}/risk/${on ? 'kill' : 'resume'}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(on ? { reason: 'manual (dashboard)' } : { token }),
    })
    return r.ok ? null : `HTTP ${r.status}`
  } catch (e) {
    return String(e)
  }
}

async function startMock() {
  const { MockEngine } = await import('../mock/engine')
  const eng = new MockEngine()
  mock = eng
  useUI.getState().setConn(true, 'mock', 'simulador local (navegador)')
  // pré-aquece ~4 min de histórico para os gráficos não começarem vazios
  const now = Date.now()
  apply(eng.hello(now - 240_000))
  for (let i = 960; i > 0; i--) for (const m of eng.step(now - i * 250)) apply(m)
  useUI.getState().bump()
  setInterval(() => { for (const m of eng.step()) enqueue(m) }, 250)
}

export function connect() {
  const url = params.get('ws') ?? import.meta.env.VITE_WS_URL ?? `ws://${location.hostname}:8000/ws`
  if (url === 'mock' || params.has('mock')) return void startMock()
  let fails = 0
  const open = () => {
    const ws = new WebSocket(url)
    ws.onopen = () => { fails = 0; useUI.getState().setConn(true, 'ws', url) }
    ws.onmessage = (ev) => {
      try {
        const m = JSON.parse(ev.data)
        if (Array.isArray(m)) m.forEach(enqueue) // mock/server.ts envia lotes
        else enqueue(m)
      } catch { /* frame inválido: ignora */ }
    }
    ws.onclose = () => {
      useUI.getState().setConn(false, 'ws', url)
      if (++fails >= 3 && !params.has('nofallback')) return void startMock()
      setTimeout(open, Math.min(1000 * 2 ** fails, 10000))
    }
  }
  open()
  // bootstrap REST: GET /snapshot -> { ts, hello, last: { <topic>: { <symbol|_>: envelope|payload } } }
  fetch(`${API}/snapshot`).then((r) => (r.ok ? r.json() : null)).then((snap) => {
    if (!snap) return
    if (snap.hello) enqueue({ v: SCHEMA_VERSION, topic: 'hello', ts: snap.ts ?? Date.now(), symbol: null, data: snap.hello })
    for (const [topic, bySym] of Object.entries((snap.last ?? {}) as Record<string, Record<string, unknown>>)) {
      for (const [sym, val] of Object.entries(bySym)) {
        if (!val || typeof val !== 'object') continue
        const e = 'topic' in val && 'data' in val ? (val as WsEnvelope)
          : ({ v: SCHEMA_VERSION, topic, ts: (val as { ts?: number }).ts ?? Date.now(), symbol: sym === '_' ? null : sym, data: val } as WsEnvelope)
        enqueue(e)
      }
    }
  }).catch(() => {})
}
