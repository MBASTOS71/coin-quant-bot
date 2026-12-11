"""Stream ao vivo (paper trading com dados reais) via WebSocket público da
Binance Spot. Não usa chave de API.

Streams combinados por símbolo:
  <s>@depth20@100ms   livro parcial top-20 (snapshot a cada 100 ms)
  <s>@aggTrade        trades agregados

Obs.: a frente de conectores (engine/connectors/binance_ws.py) é a
implementação "oficial" do conector; esta fonte é mínima e existe para o
simulador/compose funcionarem de ponta a ponta. Se o conector existir com a
mesma interface (MarketSource), engine.main o prefere.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import AsyncIterator

import websockets

from engine.schemas import OrderBookL2, PriceLevel, Side, Trade
from engine.sim.history import sym_id
from engine.sim.source import MarketEvent, tick_from_book

log = logging.getLogger(__name__)
DEFAULT_WS = "wss://stream.binance.com:9443/stream"


def parse_message(msg: dict, by_id: dict[str, str]) -> list[MarketEvent]:
    stream = msg.get("stream", "")
    data = msg.get("data", {})
    sid = stream.split("@", 1)[0].upper()
    symbol = by_id.get(sid)
    if not symbol:
        return []
    if "@depth" in stream:
        ts = int(data.get("E") or time.time() * 1000)
        book = OrderBookL2(
            symbol=symbol, ts=ts, last_update_id=data.get("lastUpdateId"),
            bids=[PriceLevel(price=float(p), qty=float(q)) for p, q in data["bids"]],
            asks=[PriceLevel(price=float(p), qty=float(q)) for p, q in data["asks"]],
        )
        if not book.bids or not book.asks:
            return []
        return [MarketEvent("book", book), MarketEvent("tick", tick_from_book(book))]
    if stream.endswith("@aggTrade"):
        tr = Trade(symbol=symbol, ts=int(data["T"]), price=float(data["p"]),
                   qty=float(data["q"]), trade_id=int(data["a"]),
                   side=Side.SELL if data["m"] else Side.BUY)
        return [MarketEvent("trade", tr)]
    return []


class LiveSource:
    name = "live"

    def __init__(self, symbols: list[str], url: str = DEFAULT_WS):
        self.symbols = symbols
        self.by_id = {sym_id(s): s for s in symbols}
        streams = "/".join(f"{sym_id(s).lower()}@{k}" for s in symbols
                           for k in ("depth20@100ms", "aggTrade"))
        self.url = f"{url}?streams={streams}"
        self._closed = False

    async def stream(self) -> AsyncIterator[MarketEvent]:
        backoff = 1.0
        while not self._closed:
            try:
                async with websockets.connect(self.url, ping_interval=20,
                                              max_size=2**22) as ws:
                    log.info("live: conectado (%d símbolos)", len(self.symbols))
                    backoff = 1.0
                    async for raw in ws:
                        for ev in parse_message(json.loads(raw), self.by_id):
                            yield ev
                        if self._closed:
                            return
            except (OSError, websockets.WebSocketException) as e:
                log.warning("live: desconectado (%s); reconectando em %.0fs", e, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def close(self) -> None:
        self._closed = True
