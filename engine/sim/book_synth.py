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
    # top-20 por volume (dez/2026): mediana de 12 amostras do bookTicker em
    # 2026-12-11; profundidade = topo do livro, com piso de 500 USDT.
    "ZEC/USDT": (0.4, 500.0),
    "XRP/USDT": (1.3, 19_000.0),
    "BNB/USDT": (0.2, 7_000.0),
    "AT/USDT": (6.7, 800.0),
    "NEAR/USDT": (3.9, 7_800.0),
    "TRX/USDT": (3.7, 23_800.0),
    "LTC/USDT": (2.5, 800.0),
    "EDEN/USDT": (6.5, 500.0),
    "PEPE/USDT": (27.8, 198_500.0),
    "DOGE/USDT": (2.1, 4_600.0),
    "STRK/USDT": (2.5, 500.0),
    "XLM/USDT": (8.2, 6_900.0),
    "ALGO/USDT": (9.9, 2_000.0),
    "SHELL/USDT": (12.9, 500.0),
    "ENA/USDT": (10.5, 23_500.0),
    "BARD/USDT": (25.5, 500.0),
    "UNI/USDT": (2.7, 6_300.0),
}
DEFAULT_PROFILE = (3.0, 10_000.0)

# ações EUA e câmbio (engine/markets.py)
from engine.markets import SPREAD_PROFILES as _MKT  # noqa: E402

PROFILE.update(_MKT)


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
