"""Tipos do motor quant.

Dados de mercado vêm do contrato compartilhado (``engine/schemas.py``):
``OrderBookL2`` / ``PriceLevel`` / ``Side``; timestamps em ms UTC.
``OrderIntent`` é a intenção de ordem interna que a estratégia entrega ao
gerenciador de risco/paper broker (que cria o ``Order`` do contrato).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from engine.schemas import OrderBookL2, PriceLevel, Side

BookSnapshot = OrderBookL2
BookLevel = PriceLevel

__all__ = ["BookSnapshot", "BookLevel", "OrderBookL2", "PriceLevel", "Side", "OrderIntent", "ms_to_s"]


def ms_to_s(ts_ms: int | float) -> float:
    return ts_ms / 1000.0


@dataclass(slots=True)
class OrderIntent:
    symbol: str
    ts: int  # ms
    side: Side
    qty: float
    limit_price: float  # preço de referência (melhor oferta do lado agressor)
    notional_usd: float
    reason: str
    edge_bps: float
    fair: float
    flatten: bool = False  # saída forçada (kill switch)
    meta: dict = field(default_factory=dict)
