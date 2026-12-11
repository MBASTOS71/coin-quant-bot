"""Dados ao vivo de câmbio pela OANDA (conta demo/practice, v20).

Só LEITURA de preços: este módulo não envia ordens. A execução continua no
paper broker do motor (DRY_RUN=true).

    GET https://stream-fxpractice.oanda.com/v3/accounts/{id}/pricing/stream
        ?instruments=EUR_USD,USD_JPY   (Authorization: Bearer <token>)
    <- {"type":"PRICE","instrument":"EUR_USD","time":"1765480000.123456789",
        "tradeable":true,"bids":[{"price":"1.16","liquidity":1000000},..],"asks":[..]}
    <- {"type":"HEARTBEAT", ...}

Câmbio não tem fita de negócios: o motor recebe só o livro (vários níveis de
liquidez). O custo é o próprio spread (conta padrão, sem comissão).

Pares com o dólar na frente (USD_JPY...) chegam invertidos ao motor como
JPY/USD: bid' = 1/ask, ask' = 1/bid e a quantidade vira unidades de JPY, para
a carteira ficar em dólar.

Mercado fecha de sexta 17h a domingo 17h (Nova York): nesse período os
preços vêm com tradeable=false e são ignorados.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import AsyncIterator

import httpx

from engine.markets import oanda_instrument
from engine.schemas import OrderBookL2, PriceLevel
from engine.sim.source import MarketEvent, tick_from_book

log = logging.getLogger(__name__)

HOSTS = {"practice": "https://stream-fxpractice.oanda.com",
         "live": "https://stream-fxtrade.oanda.com"}


def parse_time(v: str) -> int:
    """Formato UNIX ("1765480000.123456789") ou RFC3339 -> ms."""
    try:
        return int(float(v) * 1000)
    except ValueError:
        from engine.connectors.alpaca_ws import parse_ts
        return parse_ts(v)


def parse_price(msg: dict, by_instrument: dict[str, tuple[str, bool]]) -> list[MarketEvent]:
    if msg.get("type") != "PRICE" or not msg.get("tradeable", True):
        return []
    hit = by_instrument.get(msg.get("instrument", ""))
    if not hit:
        return []
    symbol, inverted = hit
    bids = [(float(l["price"]), float(l.get("liquidity") or 0)) for l in msg.get("bids", [])]
    asks = [(float(l["price"]), float(l.get("liquidity") or 0)) for l in msg.get("asks", [])]
    if not bids or not asks:
        return []
    if inverted:  # USD_JPY -> JPY/USD; liquidez em USD vira unidades de JPY
        bids, asks = ([(1 / p, q * p) for p, q in asks], [(1 / p, q * p) for p, q in bids])
    bids.sort(key=lambda x: -x[0])
    asks.sort(key=lambda x: x[0])
    if bids[0][0] >= asks[0][0]:
        return []
    book = OrderBookL2(
        symbol=symbol, ts=parse_time(str(msg["time"])),
        bids=[PriceLevel(price=p, qty=q or 1_000_000) for p, q in bids],
        asks=[PriceLevel(price=p, qty=q or 1_000_000) for p, q in asks],
    )
    return [MarketEvent("book", book), MarketEvent("tick", tick_from_book(book))]


class OandaSource:
    name = "oanda"

    def __init__(self, symbols: list[str], token: str = "", account_id: str = "",
                 env: str = "practice", host: str | None = None):
        if env != "practice":
            raise SystemExit("OANDA_ENV precisa ser 'practice' (conta demo). Conta real bloqueada.")
        self.symbols = symbols
        self.by_instrument = {}
        for s in symbols:
            inst, inv = oanda_instrument(s)
            self.by_instrument[inst] = (s, inv)
        self.token = token or os.getenv("OANDA_API_TOKEN", "")
        self.account_id = account_id or os.getenv("OANDA_ACCOUNT_ID", "")
        self.host = host or os.getenv("OANDA_STREAM_URL", HOSTS["practice"])
        self._closed = False
        self._tradeable: bool | None = None

    @property
    def url(self) -> str:
        return f"{self.host}/v3/accounts/{self.account_id}/pricing/stream"

    async def stream(self) -> AsyncIterator[MarketEvent]:
        if not (self.token and self.account_id):
            raise SystemExit("OANDA_API_TOKEN/OANDA_ACCOUNT_ID vazios: preencha o .env.cambio "
                             "com o token e o número da conta DEMO da OANDA.")
        headers = {"Authorization": f"Bearer {self.token}", "Accept-Datetime-Format": "UNIX"}
        params = {"instruments": ",".join(self.by_instrument)}
        backoff = 1.0
        while not self._closed:
            try:
                timeout = httpx.Timeout(10.0, read=30.0)  # heartbeat a cada ~5 s
                async with httpx.AsyncClient(timeout=timeout) as c:
                    async with c.stream("GET", self.url, headers=headers, params=params) as r:
                        if r.status_code in (401, 403):
                            raise PermissionError(f"OANDA recusou o token (HTTP {r.status_code})")
                        r.raise_for_status()
                        log.info("oanda: conectado (%d pares)", len(self.symbols))
                        backoff = 1.0
                        async for line in r.aiter_lines():
                            if not line.strip():
                                continue
                            msg = json.loads(line)
                            if msg.get("type") == "PRICE":
                                t = bool(msg.get("tradeable", True))
                                if t != self._tradeable:
                                    self._tradeable = t
                                    log.info("oanda: %s", "mercado ABERTO, operando" if t
                                             else "mercado fechado (fim de semana): aguardando")
                            for ev in parse_price(msg, self.by_instrument):
                                yield ev
                            if self._closed:
                                return
            except PermissionError as e:
                log.error("%s: confira OANDA_API_TOKEN e OANDA_ACCOUNT_ID da conta demo", e)
                await asyncio.sleep(120)
            except (httpx.HTTPError, OSError, json.JSONDecodeError) as e:
                log.warning("oanda: desconectado (%s); reconectando em %.0fs", e, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def close(self) -> None:
        self._closed = True
