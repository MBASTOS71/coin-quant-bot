"""Sintetiza um livro L2 plausível a partir de um preço de referência.

Livro L2 histórico da Binance não é público e gratuito; no replay geramos
um livro em torno do último trade com spread e profundidade típicos por ativo.
Isso basta para testar dashboard e pipeline, mas NÃO serve para medir edge
real de microestrutura: para isso use DATA_SOURCE=live.
"""
from __future__ import annotations

import random

from engine.schemas import OrderBookL2, PriceLevel

# spread típico (bps) e notional médio por nível (USDT) — ordem de grandeza.
PROFILE = {
    "BTC/USDT": (0.15, 250_000.0),
    "ETH/USDT": (0.4, 120_000.0),
    "SOL/USDT": (1.0, 40_000.0),
    "SUI/USDT": (2.5, 15_000.0),
}
DEFAULT_PROFILE = (3.0, 10_000.0)


class BookSynth:
    def __init__(self, levels: int = 20, seed: int | None = 7, noise: bool = True):
        """noise=False: spread fixo e profundidade simétrica (microprice = mid
        deslocado só pelo agressor). Use no backtest para não criar edge falso."""
        self.levels = levels
        self.rng = random.Random(seed)
        self.noise = noise

    def make(self, symbol: str, ts: int, ref: float,
             aggressor_buy: bool | None = None) -> OrderBookL2:
        spread_bps, lvl_usd = PROFILE.get(symbol, DEFAULT_PROFILE)
        jitter = self.rng.uniform(0.8, 1.6) if self.noise else 1.0
        spread = max(ref * spread_bps * 1e-4 * jitter, ref * 1e-6)
        # desloca o mid levemente na direção do agressor
        skew = 0.0 if aggressor_buy is None else (0.25 if aggressor_buy else -0.25)
        mid = ref + skew * spread
        tick = spread / 2
        bids, asks = [], []
        for i in range(self.levels):
            step = tick * (1 + i * 1.5)
            nb = self.rng.lognormvariate(0, 0.5) if self.noise else 1.0
            na = self.rng.lognormvariate(0, 0.5) if self.noise else 1.0
            qb = lvl_usd * (1 + 0.15 * i) * nb / ref
            qa = lvl_usd * (1 + 0.15 * i) * na / ref
            bids.append(PriceLevel(price=mid - step, qty=qb))
            asks.append(PriceLevel(price=mid + step, qty=qa))
        return OrderBookL2(symbol=symbol, ts=ts, bids=bids, asks=asks)
