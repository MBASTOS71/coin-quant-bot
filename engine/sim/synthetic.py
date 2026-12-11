"""Fonte sintética offline (GBM + saltos) para testes sem rede."""
from __future__ import annotations

import asyncio
import math
import random
from typing import AsyncIterator

from engine.bus import now_ms
from engine.schemas import Side, Trade
from engine.sim.book_synth import BookSynth
from engine.sim.source import MarketEvent, tick_from_book

START = {"BTC/USDT": 95_000.0, "ETH/USDT": 3_500.0, "SOL/USDT": 200.0, "SUI/USDT": 4.0}
VOL_ANNUAL = {"BTC/USDT": 0.55, "ETH/USDT": 0.7, "SOL/USDT": 0.9, "SUI/USDT": 1.2}


class SyntheticSource:
    name = "synthetic"

    def __init__(self, symbols: list[str], hz: float = 10.0, speed: float = 1.0,
                 seed: int = 42, max_events: int | None = None,
                 start_ts: int | None = None):
        self.symbols = symbols
        self.dt_ms = int(1000 / hz)
        self.speed = speed
        self.rng = random.Random(seed)
        self.max_events = max_events
        self.ts = start_ts or now_ms()
        self.px = {s: START.get(s, 1.0) for s in symbols}
        self.synth = BookSynth(seed=seed)
        self._closed = False

    async def stream(self) -> AsyncIterator[MarketEvent]:
        n = 0
        year_ms = 365 * 24 * 3600 * 1000
        while not self._closed:
            self.ts += self.dt_ms
            for s in self.symbols:
                sigma = VOL_ANNUAL.get(s, 1.0) * math.sqrt(self.dt_ms / year_ms)
                jump = self.rng.gauss(0, 8 * sigma) if self.rng.random() < 0.002 else 0.0
                self.px[s] *= math.exp(self.rng.gauss(0, sigma) + jump)
                buy = self.rng.random() < 0.5
                trade = Trade(symbol=s, ts=self.ts, price=self.px[s],
                              qty=abs(self.rng.lognormvariate(0, 1)) * 50 / self.px[s],
                              side=Side.BUY if buy else Side.SELL)
                book = self.synth.make(s, self.ts, self.px[s], buy)
                yield MarketEvent("trade", trade)
                yield MarketEvent("book", book)
                yield MarketEvent("tick", tick_from_book(book, last=trade.price))
                n += 1
                if self.max_events and n >= self.max_events:
                    return
            if self.speed > 0:
                await asyncio.sleep(self.dt_ms / 1000 / self.speed)

    async def close(self) -> None:
        self._closed = True
