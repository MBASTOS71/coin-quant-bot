"""Trava de custo: só abre posição se edge >= EDGE_COST_MULTIPLIER x custo.

Custo (uma perna, igual a `Signal.cost_bps` do contrato) = taxa + slippage
estimado, em bps. Com multiplicador 2x, o edge cobre a ida e a volta.
Ex.: taker 10 bps + slippage 2 bps => custo 12 bps => edge exigido 24 bps.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EdgeCheck:
    passed: bool
    edge_bps: float
    cost_bps: float
    required_bps: float


def check_edge(edge_bps: float, fee_bps: float, slippage_bps: float,
               multiple: float = 2.0) -> EdgeCheck:
    cost = fee_bps + max(slippage_bps, 0.0)
    required = multiple * cost
    return EdgeCheck(edge_bps >= required, edge_bps, cost, required)
