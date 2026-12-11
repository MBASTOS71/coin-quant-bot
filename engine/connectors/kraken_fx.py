"""Câmbio ao vivo SEM cadastro: livro de ofertas e negócios reais dos pares de
moedas da Kraken (EUR/USD, GBP/USD, AUD/USD, USD/CAD, USD/CHF), pelo
WebSocket público v2. Não usa chave e não envia ordens.

    wss://ws.kraken.com/v2
      -> {"method":"subscribe","params":{"channel":"book","symbol":[..],"depth":10}}
      -> {"method":"subscribe","params":{"channel":"trade","symbol":[..]}}
      <- {"channel":"book","type":"snapshot|update","data":[{"symbol":"EUR/USD",
          "bids":[{"price":1.078,"qty":1000}],"asks":[..],"timestamp":".."}]}
      <- {"channel":"trade","type":"update","data":[{"symbol":"EUR/USD","side":"buy",
          "price":1.078,"qty":50,"trade_id":1,"timestamp":".."}]}

Pares com o dólar na frente (USD/CAD, USD/CHF) chegam invertidos ao motor
(CAD/USD, CHF/USD) para a banca ficar em dólar.

Usado como alternativa à OANDA, que no Brasil não oferece conta demo com API.
O custo simulado continua sendo o de um broker de câmbio só-spread
(TAKER_FEE_BPS do .env.cambio); a Kraken em si cobra ~0,20% nesses pares.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import AsyncIterator

import websockets

from engine.connectors.alpaca_ws import parse_ts
from engine.connectors.orderbook import OrderBook
from engine.markets import FX_INVERTED
from engine.schemas import Side, Trade
from engine.sim.source import MarketEvent, tick_from_book

log = logging.getLogger(__name__)

WS_URL = "wss://ws.kraken.com/v2"
DEPTH = 10


# Ouro: a Kraken não tem XAU/USD "à vista", mas tem o PAX Gold, token lastreado
# em 1 onça troy de ouro físico (cotação colada no ouro, livro líquido).
ALIASES = {"XAU/USD": "PAXG/USD"}


def kraken_pair(symbol: str) -> tuple[str, bool]:
    """``EUR/USD`` -> (``EUR/USD``, False); ``CAD/USD`` -> (``USD/CAD``, True);
    ``XAU/USD`` -> (``PAXG/USD``, False)."""
    if symbol.upper() in ALIASES:
        return ALIASES[symbol.upper()], False
    base, quote = symbol.upper().split("/")
    if quote == "USD" and base in FX_INVERTED:
        return f"USD/{base}", True
    return f"{base}/{quote}", False


def _levels(raw: list[dict]) -> list[tuple[float, float]]:
    return [(float(l["price"]), float(l["qty"])) for l in raw]


class KrakenFxSource:
    name = "kraken_fx"

    def __init__(self, symbols: list[str], url: str = WS_URL, depth: int = DEPTH):
        self.symbols = symbols
        self.url = url
        self.depth = depth
        self.by_pair: dict[str, tuple[str, bool]] = {}
        for s in symbols:
            pair, inv = kraken_pair(s)
            self.by_pair[pair] = (s, inv)
        self.books: dict[str, OrderBook] = {}   # livro no formato da Kraken (não invertido)
        self.last_px: dict[str, float] = {}
        self._closed = False

    # ------------------------------------------------------------ parsing
    def _book_event(self, pair: str, ts: int) -> list[MarketEvent]:
        symbol, inv = self.by_pair[pair]
        raw = self.books[pair]
        if not raw.is_valid():
            return []
        if inv:
            bids = [(1 / p, q * p) for p, q in raw.asks]
            asks = [(1 / p, q * p) for p, q in raw.bids]
        else:
            bids, asks = raw.bids, raw.asks
        ob = OrderBook(symbol)
        ob.apply_snapshot(bids, asks, raw.last_update_id, ts)
        schema = ob.to_schema(self.depth)
        return [MarketEvent("book", schema),
                MarketEvent("tick", tick_from_book(schema, self.last_px.get(symbol)))]

    def handle(self, msg: dict) -> list[MarketEvent]:
        ch, kind = msg.get("channel"), msg.get("type")
        out: list[MarketEvent] = []
        if ch == "book" and kind in ("snapshot", "update"):
            for d in msg.get("data", []):
                pair = d.get("symbol")
                if pair not in self.by_pair:
                    continue
                ts = parse_ts(d["timestamp"]) if d.get("timestamp") else 0
                book = self.books.get(pair)
                if kind == "snapshot" or book is None:
                    book = self.books[pair] = OrderBook(pair)
                    book.apply_snapshot(_levels(d.get("bids", [])), _levels(d.get("asks", [])), 0, ts)
                else:
                    book.apply_diff(_levels(d.get("bids", [])), _levels(d.get("asks", [])),
                                    book.last_update_id + 1, ts or book.ts)
                    book.bids, book.asks = book.bids[:self.depth], book.asks[:self.depth]
                out += self._book_event(pair, ts or book.ts)
        elif ch == "trade" and kind == "update":
            for d in msg.get("data", []):
                pair = d.get("symbol")
                if pair not in self.by_pair:
                    continue
                symbol, inv = self.by_pair[pair]
                px, qty = float(d["price"]), float(d["qty"])
                side = Side.BUY if d.get("side") == "buy" else Side.SELL
                if inv:
                    px, qty = 1 / px, qty * px
                    side = Side.SELL if side is Side.BUY else Side.BUY
                self.last_px[symbol] = px
                out.append(MarketEvent("trade", Trade(
                    symbol=symbol, ts=parse_ts(d["timestamp"]), price=px, qty=qty,
                    trade_id=d.get("trade_id"), side=side)))
        return out

    # ------------------------------------------------------------- stream
    async def stream(self) -> AsyncIterator[MarketEvent]:
        pairs = list(self.by_pair)
        backoff = 1.0
        while not self._closed:
            try:
                async with websockets.connect(self.url, ping_interval=20, max_size=2**22) as ws:
                    await ws.send(json.dumps({"method": "subscribe", "params": {
                        "channel": "book", "symbol": pairs, "depth": self.depth}}))
                    await ws.send(json.dumps({"method": "subscribe", "params": {
                        "channel": "trade", "symbol": pairs, "snapshot": False}}))
                    log.info("kraken fx: conectado (%s)", ", ".join(pairs))
                    backoff = 1.0
                    self.books.clear()
                    async for raw in ws:
                        msg = json.loads(raw)
                        if msg.get("method") == "subscribe" and not msg.get("success", True):
                            log.error("kraken fx: assinatura recusada: %s", msg.get("error"))
                        for ev in self.handle(msg):
                            yield ev
                        if self._closed:
                            return
            except (OSError, websockets.WebSocketException) as e:
                log.warning("kraken fx: desconectado (%s); reconectando em %.0fs", e, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def close(self) -> None:
        self._closed = True
