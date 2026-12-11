"""Barramento engine -> api via Redis pub/sub (ver docs/ws-protocol.md)."""
from __future__ import annotations

import json
import time
from typing import Optional

from pydantic import BaseModel

from engine.schemas import SCHEMA_VERSION

CHANNEL_PREFIX = "coin:"
LAST_PREFIX = "coin:last:"
KILL_KEY = "coin:kill"


def now_ms() -> int:
    return int(time.time() * 1000)


def envelope(topic: str, data: BaseModel | dict, symbol: Optional[str] = None,
             ts: Optional[int] = None) -> str:
    payload = data.model_dump(mode="json") if isinstance(data, BaseModel) else data
    return json.dumps({
        "v": SCHEMA_VERSION,
        "topic": topic,
        "ts": ts or payload.get("ts") or now_ms(),
        "symbol": symbol or payload.get("symbol"),
        "data": payload,
    }, separators=(",", ":"))


class Bus:
    """Publicador assíncrono. `redis` = instância de redis.asyncio.Redis."""

    def __init__(self, redis):
        self.r = redis

    async def publish(self, topic: str, data: BaseModel | dict,
                      symbol: Optional[str] = None) -> None:
        if symbol is None:
            symbol = getattr(data, "symbol", None) if isinstance(data, BaseModel) \
                else data.get("symbol")
        msg = envelope(topic, data, symbol)
        pipe = self.r.pipeline()
        pipe.publish(CHANNEL_PREFIX + topic, msg)
        pipe.set(f"{LAST_PREFIX}{topic}:{symbol or '_'}", msg)
        await pipe.execute()

    async def kill_active(self) -> bool:
        return (await self.r.get(KILL_KEY)) in (b"1", "1")

    async def set_kill(self, on: bool) -> None:
        await self.r.set(KILL_KEY, "1" if on else "0")
