"""API gateway: REST + /ws. Faz fan-out do Redis (coin:*) para os clientes.

    uvicorn backend.app.main:app --port 8000

Protocolo: docs/ws-protocol.md
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
from contextlib import asynccontextmanager
from typing import Optional

import redis.asyncio as aioredis
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from engine.bus import CHANNEL_PREFIX, KILL_KEY, LAST_PREFIX, envelope, now_ms
from engine.config import get_settings
from engine.schemas import SCHEMA_VERSION

log = logging.getLogger("api")
settings = get_settings()

# Tópicos que podem ser descartados quando o cliente está lento.
DROPPABLE = {"tick", "book", "trade", "kalman", "heartbeat"}
CLIENT_QUEUE = 2000


class Client:
    def __init__(self, ws: WebSocket, symbols: Optional[set[str]],
                 topics: Optional[set[str]]):
        self.ws = ws
        self.symbols = symbols
        self.topics = topics
        self.q: asyncio.Queue[str] = asyncio.Queue(maxsize=CLIENT_QUEUE)

    def wants(self, topic: str, symbol: Optional[str]) -> bool:
        if self.topics is not None and topic not in self.topics and topic != "heartbeat":
            return False
        if symbol and self.symbols is not None and symbol not in self.symbols:
            return False
        return True

    def offer(self, topic: str, msg: str) -> None:
        try:
            self.q.put_nowait(msg)
        except asyncio.QueueFull:
            if topic in DROPPABLE:
                return
            # evento crítico: abre espaço descartando o mais antigo
            try:
                self.q.get_nowait()
            except asyncio.QueueEmpty:
                pass
            self.q.put_nowait(msg)


class Hub:
    def __init__(self):
        self.clients: set[Client] = set()

    def broadcast(self, raw: str) -> None:
        try:
            meta = json.loads(raw)
        except ValueError:
            return
        topic, symbol = meta.get("topic", ""), meta.get("symbol")
        for c in list(self.clients):
            if c.wants(topic, symbol):
                c.offer(topic, raw)


hub = Hub()


async def redis_listener(r: aioredis.Redis) -> None:
    while True:
        try:
            ps = r.pubsub()
            await ps.psubscribe(CHANNEL_PREFIX + "*")
            async for m in ps.listen():
                if m.get("type") != "pmessage":
                    continue
                data = m["data"]
                hub.broadcast(data.decode() if isinstance(data, bytes) else data)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # redis caiu: tenta de novo
            log.warning("redis listener: %s", e)
            await asyncio.sleep(2)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.redis = aioredis.from_url(settings.redis_url)
    app.state.pg = None
    try:
        import asyncpg
        app.state.pg = await asyncpg.create_pool(settings.database_url, min_size=1,
                                                 max_size=4, timeout=5)
    except Exception as e:
        log.warning("Timescale indisponível (%s); /history desativado", e)
    task = asyncio.create_task(redis_listener(app.state.redis))
    yield
    task.cancel()
    if app.state.pg:
        await app.state.pg.close()
    await app.state.redis.aclose()


app = FastAPI(title="coin-quant-bot", version=SCHEMA_VERSION, lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])


def hello_payload() -> dict:
    return {"server": "coin-quant-bot", "schema": SCHEMA_VERSION,
            "mode": settings.mode, "dry_run": settings.dry_run,
            "symbols": settings.symbols, "config": settings.public_dict()}


@app.get("/health")
async def health():
    try:
        await app.state.redis.ping()
        redis_ok = True
    except Exception:
        redis_ok = False
    return {"ok": True, "redis": redis_ok, "db": app.state.pg is not None,
            "mode": settings.mode, "dry_run": settings.dry_run}


@app.get("/config")
async def config():
    return settings.public_dict()


@app.get("/snapshot")
async def snapshot():
    out: dict[str, dict] = {}
    async for key in app.state.redis.scan_iter(match=LAST_PREFIX + "*", count=500):
        k = key.decode() if isinstance(key, bytes) else key
        _, _, topic, sym = k.split(":", 3)
        raw = await app.state.redis.get(k)
        if raw:
            out.setdefault(topic, {})[sym] = json.loads(raw)
    return {"ts": now_ms(), "hello": hello_payload(), "last": out}


async def _history(table: str, limit: int, symbol: Optional[str]):
    if not app.state.pg:
        raise HTTPException(503, "Timescale indisponível")
    limit = max(1, min(limit, 5000))
    q = f"SELECT * FROM {table} " + ("WHERE symbol=$2 " if symbol else "") + \
        "ORDER BY ts DESC LIMIT $1"
    args = (limit, symbol) if symbol else (limit,)
    rows = await app.state.pg.fetch(q, *args)
    return [dict(r) for r in rows]


@app.get("/history/fills")
async def history_fills(limit: int = 200, symbol: Optional[str] = None):
    return await _history("fills", limit, symbol)


@app.get("/history/trace")
async def history_trace(limit: int = 200, symbol: Optional[str] = None):
    return await _history("decision_trace", limit, symbol)


class KillBody(BaseModel):
    reason: str = "manual"


class ResumeBody(BaseModel):
    token: str


@app.post("/risk/kill")
async def risk_kill(body: KillBody):
    await app.state.redis.set(KILL_KEY, "1")
    msg = envelope("error", {"code": "KILL_SWITCH", "message": body.reason})
    await app.state.redis.publish(CHANNEL_PREFIX + "error", msg)
    return {"kill_switch": True, "reason": body.reason}


@app.post("/risk/resume")
async def risk_resume(body: ResumeBody):
    if settings.kill_resume_token in ("", "change-me"):
        raise HTTPException(403, "Defina KILL_RESUME_TOKEN no .env para liberar")
    if not hmac.compare_digest(body.token, settings.kill_resume_token):
        raise HTTPException(403, "token inválido")
    await app.state.redis.set(KILL_KEY, "0")
    return {"kill_switch": False}


def _csv(v: Optional[str]) -> Optional[set[str]]:
    return {x.strip() for x in v.split(",") if x.strip()} if v else None


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket, symbols: Optional[str] = Query(None),
                      topics: Optional[str] = Query(None)):
    await ws.accept()
    client = Client(ws, _csv(symbols), _csv(topics))
    hub.clients.add(client)
    await ws.send_text(envelope("hello", hello_payload()))

    async def sender():
        while True:
            await ws.send_text(await client.q.get())

    send_task = asyncio.create_task(sender())
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            op = msg.get("op")
            if op == "ping":
                await ws.send_text(envelope("heartbeat", {"seq": -1, "pong": True}))
            elif op == "subscribe":
                if msg.get("symbols"):
                    client.symbols = (client.symbols or set()) | set(msg["symbols"])
                if msg.get("topics"):
                    client.topics = (client.topics or set()) | set(msg["topics"])
            elif op == "unsubscribe":
                if msg.get("symbols") and client.symbols is not None:
                    client.symbols -= set(msg["symbols"])
                if msg.get("topics"):
                    base = client.topics if client.topics is not None else {
                        "tick", "book", "trade", "kalman", "signal", "order", "fill",
                        "portfolio", "risk", "trace", "error"}
                    client.topics = base - set(msg["topics"])
    except (WebSocketDisconnect, ValueError):
        pass
    finally:
        send_task.cancel()
        hub.clients.discard(client)
