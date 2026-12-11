"""Replay histórico: reproduz aggTrades (ou klines 1m) multi-ativo em ordem
cronológica, com controle de velocidade, gerando Trade + OrderBookL2 sintético
+ Tick no mesmo formato da fonte ao vivo.
"""
from __future__ import annotations

import asyncio
import csv
import gzip
import heapq
from pathlib import Path
from typing import AsyncIterator, Iterator

from engine.schemas import Side, Trade
from engine.sim.book_synth import BookSynth
from engine.sim.history import sym_id
from engine.sim.source import MarketEvent, tick_from_book


def _iter_aggtrades(symbol: str, files: list[Path]) -> Iterator[Trade]:
    for f in files:
        with gzip.open(f, "rt") as fh:
            for row in csv.DictReader(fh):
                maker = str(row["is_buyer_maker"]).lower() in ("true", "1")
                yield Trade(symbol=symbol, ts=int(row["ts_ms"]),
                            price=float(row["price"]), qty=float(row["qty"]),
                            side=Side.SELL if maker else Side.BUY)


def _iter_klines(symbol: str, files: list[Path]) -> Iterator[Trade]:
    """Sem aggTrades: 4 trades por candle (alta: O→L→H→C; baixa: O→H→L→C)."""
    for f in files:
        with gzip.open(f, "rt") as fh:
            for row in csv.DictReader(fh):
                t0 = int(row["ts_ms"])
                o, h, l, c = (float(row[k]) for k in ("open", "high", "low", "close"))
                q = float(row["volume"]) / 4 or 1e-9
                path = (o, l, h, c) if c >= o else (o, h, l, c)  # candle de alta: mínima antes
                prev = o
                for i, p in enumerate(path):
                    yield Trade(symbol=symbol, ts=t0 + i * 15_000, price=p, qty=q,
                                side=Side.BUY if p >= prev else Side.SELL)
                    prev = p


def discover(root: Path, symbol: str) -> tuple[str, list[Path]]:
    d = root / sym_id(symbol)
    agg = sorted(d.glob("aggTrades-*.csv.gz"))
    if agg:
        return "aggTrades", agg
    kl = sorted(d.glob("klines-1m-*.csv.gz"))
    if kl:
        return "klines", kl
    raise FileNotFoundError(
        f"Sem dados de replay para {symbol} em {d}. Rode: "
        f"python -m engine.sim.history --symbols {symbol} --days 1")


class ReplaySource:
    name = "replay"

    def __init__(self, symbols: list[str], root: str | Path = "data/replay",
                 speed: float = 10.0, book_every_ms: int = 100, loop: bool = False):
        """speed: 1 = tempo real, 10 = 10x, 0 = sem espera.
        book_every_ms: intervalo mínimo entre livros sintéticos por símbolo."""
        self.symbols = symbols
        self.root = Path(root)
        self.speed = speed
        self.book_every_ms = book_every_ms
        self.loop = loop
        self.synth = BookSynth()
        self._closed = False

    def _merged(self) -> Iterator[Trade]:
        iters = []
        for s in self.symbols:
            kind, files = discover(self.root, s)
            iters.append(_iter_aggtrades(s, files) if kind == "aggTrades"
                         else _iter_klines(s, files))
        return heapq.merge(*iters, key=lambda t: t.ts)

    async def stream(self) -> AsyncIterator[MarketEvent]:
        while True:
            last_book: dict[str, int] = {}
            prev_ts: int | None = None
            for tr in self._merged():
                if self._closed:
                    return
                if prev_ts is not None and self.speed > 0 and tr.ts > prev_ts:
                    await asyncio.sleep(min((tr.ts - prev_ts) / 1000 / self.speed, 5.0))
                prev_ts = tr.ts
                yield MarketEvent("trade", tr)
                if tr.ts - last_book.get(tr.symbol, 0) >= self.book_every_ms:
                    last_book[tr.symbol] = tr.ts
                    book = self.synth.make(tr.symbol, tr.ts, tr.price, tr.side == Side.BUY)
                    yield MarketEvent("book", book)
                    yield MarketEvent("tick", tick_from_book(book, last=tr.price))
            if not self.loop:
                return

    async def close(self) -> None:
        self._closed = True
