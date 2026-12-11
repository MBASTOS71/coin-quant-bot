"""Dados ao vivo de ações/ETFs dos EUA pela Alpaca (feed grátis IEX).

Só LEITURA de dados de mercado: este módulo não envia ordens. A execução
continua no paper broker do motor (DRY_RUN=true).

    wss://stream.data.alpaca.markets/v2/iex
      -> {"action":"auth","key":..,"secret":..}
      -> {"action":"subscribe","quotes":[..],"trades":[..]}
      <- [{"T":"q","S":"AAPL","bp":..,"bs":..,"ap":..,"as":..,"t":"..."}, ...]
      <- [{"T":"t","S":"AAPL","p":..,"s":..,"t":"..."}, ...]

As chaves são as da conta PAPER (ALPACA_API_KEY / ALPACA_API_SECRET no .env).
O tamanho do topo do livro vem em lotes de 100 ações. O feed IEX mostra só a
IEX (~2-3% do volume), então o spread visto é maior que o consolidado: isso
deixa a simulação mais conservadora, não mais otimista.

Fora do pregão regular (9h30-16h de Nova York) os eventos são descartados:
o motor só opera no pregão.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
from typing import AsyncIterator

import websockets

from engine.markets import base_of, us_regular_session
from engine.schemas import OrderBookL2, PriceLevel, Side, Trade
from engine.sim.source import MarketEvent, tick_from_book

log = logging.getLogger(__name__)

DATA_WS = "wss://stream.data.alpaca.markets/v2"
ROUND_LOT = 100


def parse_ts(s: str) -> int:
    """RFC3339 com até nanossegundos -> ms UTC."""
    s = s.rstrip("Z")
    if "." in s:
        head, frac = s.split(".", 1)
        frac = "".join(ch for ch in frac if ch.isdigit())[:6].ljust(6, "0")
        s = f"{head}.{frac}"
    t = dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc)
    return int(t.timestamp() * 1000)


def parse_message(msg: dict, by_ticker: dict[str, str],
                  last_px: dict[str, float]) -> list[MarketEvent]:
    kind = msg.get("T")
    symbol = by_ticker.get(msg.get("S", ""))
    if not symbol:
        return []
    if kind == "q":
        bp, ap = float(msg.get("bp") or 0), float(msg.get("ap") or 0)
        if bp <= 0 or ap <= 0 or bp >= ap:
            return []  # lado vazio ou livro cruzado/travado
        ts = parse_ts(msg["t"])
        book = OrderBookL2(
            symbol=symbol, ts=ts,
            bids=[PriceLevel(price=bp, qty=max(float(msg.get("bs") or 1), 1.0) * ROUND_LOT)],
            asks=[PriceLevel(price=ap, qty=max(float(msg.get("as") or 1), 1.0) * ROUND_LOT)],
        )
        return [MarketEvent("book", book),
                MarketEvent("tick", tick_from_book(book, last_px.get(symbol)))]
    if kind == "t":
        px = float(msg["p"])
        prev = last_px.get(symbol, px)
        last_px[symbol] = px
        tr = Trade(symbol=symbol, ts=parse_ts(msg["t"]), price=px, qty=float(msg.get("s") or 0),
                   trade_id=msg.get("i"), side=Side.BUY if px >= prev else Side.SELL)
        return [MarketEvent("trade", tr)]
    return []


class AlpacaSource:
    name = "alpaca"

    def __init__(self, symbols: list[str], key: str = "", secret: str = "",
                 feed: str = "iex", url: str | None = None, regular_hours_only: bool = True):
        self.symbols = symbols
        self.by_ticker = {base_of(s): s for s in symbols}
        self.key = key or os.getenv("ALPACA_API_KEY", "")
        self.secret = secret or os.getenv("ALPACA_API_SECRET", "")
        self.url = url or os.getenv("ALPACA_DATA_WS", f"{DATA_WS}/{feed}")
        self.regular_hours_only = regular_hours_only
        self.last_px: dict[str, float] = {}
        self._closed = False
        self._market_open: bool | None = None

    def _session_ok(self, ts: int) -> bool:
        if not self.regular_hours_only:
            return True
        ok = us_regular_session(ts)
        if ok != self._market_open:
            self._market_open = ok
            log.info("alpaca: %s", "pregão ABERTO, operando" if ok
                     else "fora do pregão (9h30-16h NY): aguardando abertura")
        return ok

    async def _handshake(self, ws) -> None:
        await ws.send(json.dumps({"action": "auth", "key": self.key, "secret": self.secret}))
        for _ in range(3):
            for m in json.loads(await ws.recv()):
                if m.get("T") == "error":
                    raise PermissionError(f"Alpaca recusou: {m.get('code')} {m.get('msg')}")
                if m.get("T") == "success" and m.get("msg") == "authenticated":
                    tick = list(self.by_ticker)
                    await ws.send(json.dumps({"action": "subscribe", "quotes": tick, "trades": tick}))
                    return
        raise PermissionError("Alpaca não confirmou a autenticação")

    async def stream(self) -> AsyncIterator[MarketEvent]:
        if not (self.key and self.secret):
            raise SystemExit("ALPACA_API_KEY/ALPACA_API_SECRET vazios: preencha o .env.acoes "
                             "com as chaves da conta PAPER da Alpaca.")
        backoff = 1.0
        while not self._closed:
            try:
                async with websockets.connect(self.url, ping_interval=20, max_size=2**22) as ws:
                    await self._handshake(ws)
                    log.info("alpaca: conectado (%d ativos, %s)", len(self.symbols), self.url)
                    backoff = 1.0
                    async for raw in ws:
                        for m in json.loads(raw):
                            if m.get("T") == "error":
                                log.warning("alpaca: %s", m)
                                continue
                            for ev in parse_message(m, self.by_ticker, self.last_px):
                                if self._session_ok(ev.ts):
                                    yield ev
                        if self._closed:
                            return
            except PermissionError as e:
                log.error("%s (confira as chaves PAPER; só 1 conexão por conta no plano grátis)", e)
                await asyncio.sleep(min(backoff * 10, 120))
                backoff = min(backoff * 2, 60)
            except (OSError, websockets.WebSocketException) as e:
                log.warning("alpaca: desconectado (%s); reconectando em %.0fs", e, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def close(self) -> None:
        self._closed = True
