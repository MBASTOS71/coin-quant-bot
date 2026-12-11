"""Gerador sintético de livro L2 para testes e backtest rápido (sem rede).

Preço latente: log-preço com regimes de tendência (Markov) + volatilidade por
ativo. O livro tem spread em ticks e profundidade cujo desbalanço é
correlacionado com o próximo movimento (como em mercados reais), o que dá ao
microprice algum poder preditivo. Não é um modelo de mercado fiel; serve para
exercitar o pipeline de ponta a ponta e verificar travas.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterator

import numpy as np

from engine.schemas import OrderBookL2, PriceLevel

# preço inicial, vol anual aproximada, tick, spread típico (ticks), qty base por nível
ASSETS = {
    "BTC/USDT": (95_000.0, 0.55, 0.01, 1, 0.5),
    "ETH/USDT": (3_500.0, 0.70, 0.01, 1, 8.0),
    "SOL/USDT": (200.0, 0.90, 0.01, 1, 120.0),
    "SUI/USDT": (4.0, 1.20, 0.0001, 1, 8_000.0),
}


@dataclass
class SynthConfig:
    seconds: int = 6 * 3600
    dt: float = 1.0
    levels: int = 10
    trend_bps_s: float = 0.6  # drift nos regimes de tendência
    p_switch: float = 1 / 900  # troca de regime ~ a cada 15 min
    imbalance_signal: float = 0.6
    seed: int = 7
    start_ts: float = 1_765_411_200.0  # 2025-12-11 00:00 UTC


def generate(symbols: tuple[str, ...], cfg: SynthConfig | None = None) -> Iterator[OrderBookL2]:
    cfg = cfg or SynthConfig()
    rng = np.random.default_rng(cfg.seed)
    n = int(cfg.seconds / cfg.dt)
    state = {}
    for s in symbols:
        p0, vol, tick, spr, q0 = ASSETS[s]
        state[s] = {"logp": math.log(p0), "regime": 0, "sig": vol / math.sqrt(365 * 86400)}
    for i in range(n):
        ts = cfg.start_ts + i * cfg.dt
        for s in symbols:
            p0, vol, tick, spr, q0 = ASSETS[s]
            st = state[s]
            if rng.random() < cfg.p_switch:
                st["regime"] = int(rng.choice([-1, 0, 0, 1]))
            drift = st["regime"] * cfg.trend_bps_s / 1e4 * cfg.dt
            shock = st["sig"] * math.sqrt(cfg.dt) * rng.standard_normal()
            # desbalanço do livro antecipa parte do próximo retorno
            next_ret = drift + shock
            z = next_ret / (st["sig"] * math.sqrt(cfg.dt) + 1e-12)
            imb = float(np.tanh(cfg.imbalance_signal * z + 0.3 * rng.standard_normal()))
            mid = math.exp(st["logp"])
            half = max(spr * tick, tick) / 2
            bid0 = math.floor((mid - half) / tick) * tick
            ask0 = bid0 + spr * tick
            bids, asks = [], []
            for k in range(cfg.levels):
                scale = q0 * (1 + 0.5 * k) * rng.uniform(0.6, 1.4)
                # model_construct: sem validação pydantic (rápido para backtest)
                bids.append(PriceLevel.model_construct(price=round(bid0 - k * tick, 10), qty=scale * (1 + imb) if k < 3 else scale))
                asks.append(PriceLevel.model_construct(price=round(ask0 + k * tick, 10), qty=scale * (1 - imb) if k < 3 else scale))
            yield OrderBookL2.model_construct(symbol=s, ts=int(ts * 1000), bids=bids, asks=asks, last_update_id=None)
            st["logp"] += next_ret
