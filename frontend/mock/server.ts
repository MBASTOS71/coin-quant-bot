/**
 * Mock WS local: mesmo contrato do backend (docs/ws-protocol.md),
 * em ws://localhost:8000/ws + POST /risk/kill|resume + GET /health.
 * Uso: npm run mock   (e em outro terminal: npm run dev)
 * Dados 100% sintéticos, modo PAPER, DRY_RUN=true.
 */
import { createServer } from 'node:http'
import { WebSocketServer, type WebSocket } from 'ws'
import { MockEngine } from '../src/mock/engine.ts'

const port = Number(process.env.MOCK_PORT ?? 8000)
const eng = new MockEngine()
const clients = new Set<WebSocket>()

const history: unknown[] = []
const now = Date.now()
history.push(eng.hello(now - 240_000))
for (let i = 960; i > 0; i--) for (const m of eng.step(now - i * 250)) if (m.topic !== 'book') history.push(m)

const http = createServer((req, res) => {
  res.setHeader('Access-Control-Allow-Origin', '*')
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type')
  if (req.method === 'OPTIONS') return void res.end()
  if (req.url === '/health') return void res.end(JSON.stringify({ ok: true, mock: true }))
  if (req.url === '/snapshot') return void res.end(JSON.stringify({ ts: Date.now(), hello: eng.hello().data, last: {} }))
  if (req.method === 'POST' && (req.url === '/risk/kill' || req.url === '/risk/resume')) {
    eng.setKill(req.url === '/risk/kill', 'manual (dashboard)')
    return void res.end(JSON.stringify({ ok: true }))
  }
  res.statusCode = 404
  res.end()
})
const wss = new WebSocketServer({ server: http, path: '/ws' })

wss.on('connection', (ws) => {
  clients.add(ws)
  ws.send(JSON.stringify(eng.hello()))
  // um envelope por frame, como no protocolo
  for (const m of history.slice(-15000)) ws.send(JSON.stringify(m))
  ws.on('close', () => clients.delete(ws))
})

setInterval(() => {
  const batch = eng.step()
  for (const m of batch) if (m.topic !== 'book') history.push(m)
  if (history.length > 25000) history.splice(1, history.length - 15000)
  const frames = batch.map((m) => JSON.stringify(m))
  for (const c of clients) if (c.readyState === c.OPEN) for (const f of frames) c.send(f)
}, 250)

http.listen(port, () => console.log(`[mock] ws://localhost:${port}/ws  (PAPER, DRY_RUN=true, dados sintéticos)`))
