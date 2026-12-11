"""Cálculo de Edge (vantagem) e trava de custo.

Definições (bps = 1e-4):

    edge_buy_gross  = (fair_h - best_ask) / best_ask * 1e4
    edge_sell_gross = (best_bid - fair_h) / best_bid * 1e4

onde ``fair_h`` é o preço justo previsto pelo Kalman no horizonte de decisão.

Custos: ``cost_bps`` = taxa(s) + slippage estimado caminhando no livro para o
notional desejado. No modo ``roundtrip`` (padrão, conservador) a entrada é
cobrada pela ida e pela volta: 2*fee + slip_entrada + slip_saída(estimado igual).

Trava: só passa se ``edge_gross >= cost_multiple * cost_bps`` (padrão 2x),
se o slippage estimado <= ``max_slippage_bps`` (10 bps) e se o notional
respeitar o mínimo da exchange (~10 USDT na Binance Spot).
"""
from __future__ import annotations

from dataclasses import dataclass

from .types import BookLevel, BookSnapshot, Side


@dataclass(slots=True)
class EdgeConfig:
    taker_fee_bps: float = 10.0  # Binance Spot VIP0 = 0.10% (7.5 com BNB)
    cost_multiple: float = 2.0  # edge >= 2x custos
    max_slippage_bps: float = 10.0
    min_notional: float = 10.0  # USDT
    roundtrip: bool = True


@dataclass(slots=True)
class EdgeResult:
    side: Side
    gross_bps: float
    cost_bps: float
    net_bps: float
    slippage_bps: float
    required_bps: float
    passes: bool
    reason: str


def estimate_slippage_bps(levels: list[BookLevel], notional: float) -> float:
    """VWAP de execução caminhando no livro vs melhor preço, em bps.

    Retorna ``inf`` se o livro não tiver profundidade suficiente.
    """
    if not levels or notional <= 0:
        return 0.0
    best = levels[0].price
    remaining = notional
    cost = 0.0
    qty = 0.0
    for lvl in levels:
        lvl_notional = lvl.price * lvl.qty
        take = min(remaining, lvl_notional)
        q = take / lvl.price
        cost += q * lvl.price
        qty += q
        remaining -= take
        if remaining <= 1e-12:
            break
    if remaining > 1e-9 or qty <= 0:
        return float("inf")
    vwap = cost / qty
    return abs(vwap - best) / best * 1e4


def compute_edge(
    book: BookSnapshot,
    fair: float,
    side: Side,
    notional: float,
    cfg: EdgeConfig,
) -> EdgeResult:
    if side is Side.BUY:
        ref = book.best_ask
        gross = (fair - ref) / ref * 1e4
        slip = estimate_slippage_bps(book.asks, notional)
    else:
        ref = book.best_bid
        gross = (ref - fair) / ref * 1e4
        slip = estimate_slippage_bps(book.bids, notional)

    if cfg.roundtrip:
        cost = 2 * cfg.taker_fee_bps + 2 * slip
    else:
        cost = cfg.taker_fee_bps + slip
    required = cfg.cost_multiple * cost
    net = gross - cost

    if notional < cfg.min_notional:
        ok, why = False, f"notional {notional:.2f} < mínimo {cfg.min_notional:.2f}"
    elif slip > cfg.max_slippage_bps:
        ok, why = False, f"slippage {slip:.2f}bps > máx {cfg.max_slippage_bps:.2f}bps"
    elif gross < required:
        ok, why = False, f"edge {gross:.2f}bps < {cfg.cost_multiple:g}x custo ({required:.2f}bps)"
    else:
        ok, why = True, f"edge {gross:.2f}bps >= {cfg.cost_multiple:g}x custo ({required:.2f}bps)"
    return EdgeResult(side, gross, cost, net, slip, required, ok, why)
