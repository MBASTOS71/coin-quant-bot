"""Estimativa de slippage caminhando o livro e preço-limite de proteção."""
from __future__ import annotations

from dataclasses import dataclass

from engine.connectors.orderbook import OrderBook
from engine.schemas import Side


@dataclass(frozen=True)
class SweepEstimate:
    filled_qty: float
    avg_price: float
    worst_price: float
    slippage_bps: float   # vs. mid; positivo = pior para quem agride
    fully_filled: bool


def estimate_sweep(book: OrderBook, side: Side, qty: float) -> SweepEstimate | None:
    """Simula uma ordem a mercado de `qty` contra o livro atual."""
    mid = book.mid
    if mid is None or qty <= 0:
        return None
    levels = book.asks if side == Side.BUY else book.bids
    remaining, cost, worst = qty, 0.0, levels[0][0]
    for price, size in levels:
        take = min(remaining, size)
        cost += take * price
        remaining -= take
        worst = price
        if remaining <= 1e-15:
            break
    filled = qty - max(remaining, 0.0)
    if filled <= 0:
        return None
    avg = cost / filled
    sign = 1 if side == Side.BUY else -1
    slip = sign * (avg - mid) / mid * 1e4
    return SweepEstimate(filled, avg, worst, slip, remaining <= 1e-15)


def protection_limit(mid: float, side: Side, max_slippage_bps: float) -> float:
    """Preço-limite máximo (compra) / mínimo (venda) aceitável."""
    f = max_slippage_bps / 1e4
    return mid * (1 + f) if side == Side.BUY else mid * (1 - f)
