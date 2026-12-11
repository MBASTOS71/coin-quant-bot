"""Trava de custo: só abre posição se edge >= EDGE_COST_MULTIPLIER x custo.

Custo round-trip (igual a `Signal.cost_bps` do contrato):
    taxa de entrada + taxa de saída + slippage de entrada + slippage de saída
A saída é sempre tratada como taker (pior caso). Ex. com taker 10 bps e
2 bps de slippage em cada ponta: custo 24 bps => edge exigido 48 bps (2x).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EdgeCheck:
    passed: bool
    edge_bps: float
    cost_bps: float
    required_bps: float


def round_trip_cost_bps(entry_fee_bps: float, exit_fee_bps: float,
                        entry_slippage_bps: float = 0.0,
                        exit_slippage_bps: float = 0.0) -> float:
    return (entry_fee_bps + exit_fee_bps
            + max(entry_slippage_bps, 0.0) + max(exit_slippage_bps, 0.0))


def check_edge(edge_bps: float, cost_bps: float, multiple: float = 2.0) -> EdgeCheck:
    required = multiple * cost_bps
    return EdgeCheck(edge_bps >= required, edge_bps, cost_bps, required)
