"""Replay histórico: reproduz aggTrades ou klines (1s, 1m, ...) multi-ativo em
ordem cronológica, gerando Trade + OrderBookL2 sintético + Tick no mesmo
formato da fonte ao vivo.

- `iter_events(...)`: gerador síncrono, o mais rápido possível (backtest).
- `ReplaySource`: fonte assíncrona com controle de velocidade (dashboard).
"""
from __future__ import annotations

import asyncio
import csv
import gzip
import heapq
import re
from pathlib import Path
from typing import AsyncIterator, Iterator

from engine.schemas import Side, Trade
from engine.sim.book_synth import BookSynth
from engine.sim.history import INTERVAL_MS, sym_id
from engine.sim.source import MarketEvent, tick_from_book


def _iter_aggtrades(symbol: str, files: list[Path]) -> Iterator[Trade]:
    for f in files:
        with gzip.open(f, "rt") as fh:
            for row in csv.DictReader(fh):
                maker = str(row["is_buyer_maker"]).lower() in ("true", "1")
                yield Trade(symbol=symbol, ts=int(row["ts_ms"]),
                            price=float(row["price"]), qty=float(row["qty"]),
                            side=Side.SELL if maker else Side.BUY)


def _iter_klines(symbol: str, files: list[Path], interval_ms: int) -> Iterator[Trade]:
    """Candles → trades. Até 1s: 1 trade no fechamento. Acima: 4 trades por
    candle (alta: O→L→H→C; baixa: O→H→L→C), espaçados em interval/4."""
    single = interval_ms <= 1_000
    step = interval_ms // 4
    prev_close: float | None = None
    for f in files:
        with gzip.open(f, "rt") as fh:
            for row in csv.DictReader(fh):
                t0 = int(row["ts_ms"])
                o, h, l, c = (float(row[k]) for k in ("open", "high", "low", "close"))
                vol = float(row["volume"]) or 1e-9
                if single:
                    ref = prev_close if prev_close is not None else o
                    yield Trade(symbol=symbol, ts=t0 + interval_ms - 1, price=c, qty=vol,
                                side=Side.BUY if c >= ref else Side.SELL)
                    prev_close = c
                    continue
                path = (o, l, h, c) if c >= o else (o, h, l, c)
                prev = o
                for i, p in enumerate(path):
                    yield Trade(symbol=symbol, ts=t0 + i * step, price=p, qty=vol / 4,
                                side=Side.BUY if p >= prev else Side.SELL)
                    prev = p
                prev_close = c


_KL = re.compile(r"klines-(\w+?)-\d{4}-\d{2}-\d{2}\.csv\.gz$")


def discover(root: Path, symbol: str, prefer: str | None = None) -> tuple[str, list[Path]]:
    """Retorna (tipo, arquivos). tipo = "aggTrades" ou "klines-<int>".
    prefer: "aggTrades" ou um intervalo ("1s", "1m") para escolher entre vários."""
    d = Path(root) / sym_id(symbol)
    options: dict[str, list[Path]] = {}
    agg = sorted(d.glob("aggTrades-*.csv.gz"))
    if agg:
        options["aggTrades"] = agg
    for f in sorted(d.glob("klines-*.csv.gz")):
        m = _KL.search(f.name)
        if m:
            options.setdefault(f"klines-{m.group(1)}", []).append(f)
    if not options:
        raise FileNotFoundError(
            f"Sem dados de replay para {symbol} em {d}. Rode: "
            f"python -m engine.sim.history --symbols {symbol} --days 1")
    if prefer:
        key = prefer if prefer == "aggTrades" else f"klines-{prefer}"
        if key in options:
            return key, options[key]
    for key in ("aggTrades", "klines-1s", "klines-1m"):
        if key in options:
            return key, options[key]
    key = next(iter(options))
    return key, options[key]


def iter_trades(symbols: list[str], root: str | Path,
                prefer: str | None = None) -> Iterator[Trade]:
    iters = []
    for s in symbols:
        kind, files = discover(Path(root), s, prefer)
        if kind == "aggTrades":
            iters.append(_iter_aggtrades(s, files))
        else:
            iters.append(_iter_klines(s, files, INTERVAL_MS.get(kind[7:], 60_000)))
    return heapq.merge(*iters, key=lambda t: t.ts)


def iter_events(symbols: list[str], root: str | Path, book_every_ms: int = 100,
                synth: BookSynth | None = None,
                prefer: str | None = None, ticks: bool = True) -> Iterator[MarketEvent]:
    synth = synth or BookSynth()
    last_book: dict[str, int] = {}
    for tr in iter_trades(symbols, root, prefer):
        yield MarketEvent("trade", tr)
        if tr.ts - last_book.get(tr.symbol, -10**15) >= book_every_ms:
            last_book[tr.symbol] = tr.ts
            book = synth.make(tr.symbol, tr.ts, tr.price, tr.side == Side.BUY)
            yield MarketEvent("book", book)
            if ticks:
                yield MarketEvent("tick", tick_from_book(book, last=tr.price))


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
        self._closed = False

    async def stream(self) -> AsyncIterator[MarketEvent]:
        while True:
            prev_ts: int | None = None
            for ev in iter_events(self.symbols, self.root, self.book_every_ms):
                if self._closed:
                    return
                if ev.topic == "trade":
                    if prev_ts is not None and self.speed > 0 and ev.ts > prev_ts:
                        await asyncio.sleep(min((ev.ts - prev_ts) / 1000 / self.speed, 5.0))
                    elif self.speed <= 0:
                        await asyncio.sleep(0)
                    prev_ts = ev.ts
                yield ev
            if not self.loop:
                return

    async def close(self) -> None:
        self._closed = True
