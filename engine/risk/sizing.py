"""Dimensionamento de posição com compounding.

Com COMPOUNDING=true, o teto por posição é MAX_POSITION_PCT x equity atual
(lucros aumentam o tamanho, perdas o reduzem). Com false, a base é fixa em
PAPER_STARTING_CAPITAL.
"""
from __future__ import annotations

from dataclasses import dataclass

from engine.config import Settings
from engine.connectors.exchange_info import SymbolFilters
from engine.execution.portfolio import Portfolio


@dataclass(frozen=True)
class SizeResult:
    qty: float
    notional: float
    cap_notional: float     # teto da posição neste momento
    room_notional: float    # quanto ainda cabe no par
    reason: str = ""        # vazio se ok

    @property
    def ok(self) -> bool:
        return not self.reason and self.qty > 0


def position_cap(portfolio: Portfolio, s: Settings) -> float:
    base = portfolio.equity if s.compounding else s.paper_starting_capital
    return max(base, 0.0) * s.max_position_pct


def min_notional(s: Settings, flt: SymbolFilters) -> float:
    return max(s.min_notional_usd, flt.min_notional)


def size_buy(price: float, symbol: str, portfolio: Portfolio, s: Settings,
             flt: SymbolFilters, fee_rate: float,
             requested_notional: float | None = None) -> SizeResult:
    cap = position_cap(portfolio, s)
    room = max(cap - portfolio.exposure(symbol), 0.0)
    want = room if requested_notional is None else min(requested_notional, room)
    affordable = portfolio.cash / (1 + fee_rate)
    notional = min(want, affordable)
    qty = flt.round_qty(notional / price) if price > 0 else 0.0
    notional = qty * price
    mn = min_notional(s, flt)
    if qty <= 0 or qty < flt.min_qty or notional < mn:
        if room < mn:
            why = "sem espaço no limite de posição"
        elif affordable < mn:
            why = "saldo insuficiente"
        else:
            why = "abaixo do valor mínimo de ordem"
        return SizeResult(0.0, 0.0, cap, room,
                          f"{why} (mín {mn:.2f} USDT, espaço {room:.2f})")
    return SizeResult(qty, notional, cap, room)
