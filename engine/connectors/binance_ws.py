"""Conector Binance Spot via WebSocket nativo (somente dados públicos).

Streams combinados por par:
  <sym>@depth20@100ms  -> snapshot L2 top-20 a cada 100 ms (sem sincronizar diffs)
  <sym>@aggTrade       -> trades agregados
  <sym>@bookTicker     -> melhor bid/ask em tempo real

Emite modelos de engine/schemas.py: `OrderBookL2`, `Trade`, `Tick`.
Também mantém `self.books[symbol]` (OrderBook local, usado pelo paper broker
e pelo risco).

Robustez:
  - reconexão com backoff exponencial + jitter
  - watchdog de inatividade (reconecta se nenhum evento em `stale_after` s)
  - rotação preventiva antes do corte de 24 h da Binance
  - ping/pong tratado pela lib `websockets`

Nenhuma chave de API é usada: o conector lê apenas dados públicos.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import time
from typing import Awaitable, Callable, Union

from engine.schemas import OrderBookL2, Side, Tick, Trade

from .orderbook import OrderBook

log = logging.getLogger(__name__)

DEFAULT_WS_URL = os.getenv("BINANCE_WS_URL", "wss://stream.binance.com:9443")

MarketEvent = Union[OrderBookL2, Trade, Tick]
Handler = Callable[[MarketEvent], Union[Awaitable[None], None]]
StatusHandler = Callable[[str, dict], Union[Awaitable[None], None]]


def now_ms() -> int:
    return int(time.time() * 1000)


def to_stream_symbol(symbol: str) -> str:
    """'BTC/USDT' -> 'btcusdt'."""
    return symbol.replace("/", "").replace("-", "").lower()


def build_stream_url(symbols: list[str], base: str = DEFAULT_WS_URL) -> str:
    parts: list[str] = []
    for s in symbols:
        ss = to_stream_symbol(s)
        parts += [f"{ss}@depth20@100ms", f"{ss}@aggTrade", f"{ss}@bookTicker"]
    return f"{base}/stream?streams={'/'.join(parts)}"


def backoff_delay(attempt: int, base: float = 0.5, cap: float = 30.0) -> float:
    """Backoff exponencial com jitter (metade fixa + metade aleatória)."""
    exp = min(cap, base * (2 ** attempt))
    return random.uniform(exp / 2, exp)


class BinanceSpotWS:
    def __init__(
        self,
        symbols: list[str],
        on_event: Handler | None = None,
        on_status: StatusHandler | None = None,
        base_url: str = DEFAULT_WS_URL,
        stale_after: float = 15.0,
        rotate_after: float = 23 * 3600,
    ) -> None:
        self.symbols = symbols
        self._sym_map = {to_stream_symbol(s): s for s in symbols}
        self.books: dict[str, OrderBook] = {s: OrderBook(s) for s in symbols}
        self.last_price: dict[str, float] = {}
        self.on_event = on_event
        self.on_status = on_status
        self.url = build_stream_url(symbols, base_url)
        self.stale_after = stale_after
        self.rotate_after = rotate_after
        self._stop = asyncio.Event()
        self.connected = False
        self.reconnects = 0
        self.last_msg_ms = 0
        self.msg_count = 0

    # ------------------------------------------------------------------ parse
    def handle_message(self, raw: str | bytes, recv_ms: int | None = None) -> MarketEvent | None:
        """Processa uma mensagem do stream combinado e devolve o evento."""
        msg = json.loads(raw)
        stream: str = msg.get("stream", "")
        data = msg.get("data", {})
        if "@" not in stream:
            return None
        ss, kind = stream.split("@", 1)
        symbol = self._sym_map.get(ss)
        if symbol is None:
            return None
        ts = recv_ms or now_ms()

        if kind.startswith("depth"):
            book = self.books[symbol]
            book.apply_snapshot(
                [(float(p), float(q)) for p, q in data.get("bids", [])],
                [(float(p), float(q)) for p, q in data.get("asks", [])],
                int(data.get("lastUpdateId", 0)), ts,
            )
            return book.to_schema() if book.is_valid() else None

        if kind == "aggTrade":
            price = float(data["p"])
            self.last_price[symbol] = price
            return Trade(
                symbol=symbol, ts=int(data["T"]), price=price, qty=float(data["q"]),
                # m=True: comprador é maker => agressor vendedor
                side=Side.SELL if data["m"] else Side.BUY,
                trade_id=int(data["a"]),
            )

        if kind == "bookTicker":
            bid, ask = float(data["b"]), float(data["a"])
            bq, aq = float(data["B"]), float(data["A"])
            if bid <= 0 or ask <= 0:
                return None
            mid = (bid + ask) / 2
            micro = (bid * aq + ask * bq) / (bq + aq) if bq + aq > 0 else mid
            return Tick(
                symbol=symbol, ts=ts, bid=bid, ask=ask, bid_qty=bq, ask_qty=aq,
                last=self.last_price.get(symbol, mid), mid=mid, microprice=micro,
            )
        return None

    async def _emit(self, ev: MarketEvent) -> None:
        if self.on_event is None:
            return
        res = self.on_event(ev)
        if asyncio.iscoroutine(res):
            await res

    async def _status(self, state: str, **info) -> None:
        if self.on_status:
            res = self.on_status(state, info)
            if asyncio.iscoroutine(res):
                await res

    # ------------------------------------------------------------------- loop
    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        import websockets  # import tardio: os testes de parse não precisam da lib

        attempt = 0
        while not self._stop.is_set():
            try:
                async with websockets.connect(
                    self.url, ping_interval=20, ping_timeout=20,
                    max_size=2 ** 22, open_timeout=10,
                ) as ws:
                    self.connected = True
                    attempt = 0
                    opened = time.monotonic()
                    await self._status("connected", url=self.url)
                    log.info("Binance WS conectado (%d pares)", len(self.symbols))
                    while not self._stop.is_set():
                        if time.monotonic() - opened > self.rotate_after:
                            log.info("Rotação preventiva da conexão (24h)")
                            break
                        try:
                            raw = await asyncio.wait_for(ws.recv(), self.stale_after)
                        except asyncio.TimeoutError:
                            log.warning("Stream inativo há %.0fs, reconectando",
                                        self.stale_after)
                            break
                        self.last_msg_ms = now_ms()
                        self.msg_count += 1
                        try:
                            ev = self.handle_message(raw, self.last_msg_ms)
                        except (ValueError, KeyError, TypeError) as e:
                            log.warning("Mensagem inválida descartada: %s", e)
                            continue
                        if ev is not None:
                            await self._emit(ev)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # rede, handshake, fechamento remoto
                log.warning("Binance WS erro: %s", e)
            finally:
                if self.connected:
                    self.connected = False
                    await self._status("disconnected")
            if self._stop.is_set():
                break
            self.reconnects += 1
            delay = backoff_delay(attempt)
            attempt += 1
            await self._status("reconnecting", attempt=attempt, delay=delay)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass


# --------------------------------------------------------------------------- #
# Adaptador MarketSource (engine/sim/source.py) usado por build_source("live")
# --------------------------------------------------------------------------- #
try:
    from engine.sim.source import MarketEvent as _SourceEvent
except ImportError:  # engine/sim ainda não presente: estrutura compatível
    from dataclasses import dataclass as _dc

    @_dc(slots=True)
    class _SourceEvent:  # type: ignore[no-redef]
        topic: str
        data: MarketEvent

        @property
        def symbol(self) -> str:
            return self.data.symbol

        @property
        def ts(self) -> int:
            return self.data.ts


_TOPIC = {OrderBookL2: "book", Trade: "trade", Tick: "tick"}


class BinanceSource:
    """Fonte live: `async for ev in BinanceSource(syms).stream()`.

    Eventos `MarketEvent(topic in {"book","trade","tick"}, data=schema)`.
    Fila limitada: se o consumidor atrasar, descarta o evento de livro/tick
    mais antigo (trades nunca são descartados).
    """

    name = "binance-live"

    def __init__(self, symbols: list[str], max_queue: int = 10_000, **ws_kwargs) -> None:
        self.ws = BinanceSpotWS(symbols, on_event=self._push, **ws_kwargs)
        self._q: asyncio.Queue = asyncio.Queue(maxsize=max_queue)
        self._task: asyncio.Task | None = None
        self.dropped = 0

    @property
    def books(self) -> dict[str, OrderBook]:
        return self.ws.books

    def _push(self, ev: MarketEvent) -> None:
        item = _SourceEvent(_TOPIC[type(ev)], ev)
        if self._q.full():
            if item.topic != "trade":
                self.dropped += 1
                return
            try:
                self._q.get_nowait()
                self.dropped += 1
            except asyncio.QueueEmpty:
                pass
        self._q.put_nowait(item)

    async def stream(self):
        if self._task is None:
            self._task = asyncio.create_task(self.ws.run())
        while True:
            get = asyncio.create_task(self._q.get())
            done, _ = await asyncio.wait({get, self._task},
                                         return_when=asyncio.FIRST_COMPLETED)
            if get in done:
                yield get.result()
                continue
            get.cancel()
            return  # conexão encerrada (close())

    async def close(self) -> None:
        self.ws.stop()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, 5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._task.cancel()
