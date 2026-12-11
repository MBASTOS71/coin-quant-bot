"""Carteira spot (sem alavancagem, sem venda a descoberto).

`snapshot()` produz o `schemas.Portfolio` publicado no tópico `portfolio`.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from engine.schemas import Fill, Portfolio as PortfolioSchema
from engine.schemas import Position as PositionSchema
from engine.schemas import Side, TradeMode

from .types import now_ms


@dataclass
class Position:
    symbol: str
    qty: float = 0.0
    avg_cost: float = 0.0     # preço médio incluindo a taxa de compra
    realized_pnl: float = 0.0
    bought_qty: float = 0.0   # acumulado (para % matched inventory)
    sold_qty: float = 0.0

    def unrealized(self, mark: float) -> float:
        return (mark - self.avg_cost) * self.qty


@dataclass
class Portfolio:
    cash: float                                   # USDT livre
    initial_capital: float = 0.0
    mode: TradeMode = TradeMode.PAPER
    positions: dict[str, Position] = field(default_factory=dict)
    marks: dict[str, float] = field(default_factory=dict)
    fees_paid: float = 0.0
    trade_pnls: list[float] = field(default_factory=list)   # PnL por venda
    started_ms: int = field(default_factory=now_ms)

    def __post_init__(self) -> None:
        if not self.initial_capital:
            self.initial_capital = self.cash

    def pos(self, symbol: str) -> Position:
        if symbol not in self.positions:
            self.positions[symbol] = Position(symbol)
        return self.positions[symbol]

    def mark(self, symbol: str, price: float) -> None:
        if price and price > 0:
            self.marks[symbol] = price

    def exposure(self, symbol: str) -> float:
        p = self.positions.get(symbol)
        if not p or p.qty == 0:
            return 0.0
        return p.qty * self.marks.get(symbol, p.avg_cost)

    @property
    def gross_exposure(self) -> float:
        return sum(self.exposure(s) for s in self.positions)

    @property
    def equity(self) -> float:
        return self.cash + self.gross_exposure

    @property
    def realized_pnl(self) -> float:
        return sum(p.realized_pnl for p in self.positions.values())

    @property
    def unrealized_pnl(self) -> float:
        return sum(p.unrealized(self.marks.get(s, p.avg_cost))
                   for s, p in self.positions.items() if p.qty)

    def apply_fill(self, fill: Fill) -> float:
        """Atualiza caixa e posição. Retorna o PnL realizado (vendas)."""
        p = self.pos(fill.symbol)
        self.fees_paid += fill.fee_usd
        if fill.side == Side.BUY:
            cost = fill.notional_usd + fill.fee_usd
            if cost > self.cash + 1e-9:
                raise ValueError("saldo insuficiente (spot sem alavancagem)")
            new_qty = p.qty + fill.qty
            p.avg_cost = (p.avg_cost * p.qty + cost) / new_qty
            p.qty = new_qty
            p.bought_qty += fill.qty
            self.cash -= cost
            return 0.0
        if fill.qty > p.qty + 1e-12:
            raise ValueError("venda maior que a posição (sem short em spot)")
        proceeds = fill.notional_usd - fill.fee_usd
        pnl = proceeds - p.avg_cost * fill.qty
        p.qty -= fill.qty
        p.sold_qty += fill.qty
        if p.qty < 1e-12:
            p.qty, p.avg_cost = 0.0, 0.0
        p.realized_pnl += pnl
        self.cash += proceeds
        self.trade_pnls.append(pnl)
        return pnl

    # ----------------------------------------------------------- publicação
    def matched_inventory_pct(self) -> float:
        """Fração (0..1) do volume comprado já casada com vendas."""
        bought = sum(p.bought_qty * self.marks.get(s, p.avg_cost or 0)
                     for s, p in self.positions.items())
        sold = sum(p.sold_qty * self.marks.get(s, p.avg_cost or 0)
                   for s, p in self.positions.items())
        return 0.0 if bought <= 0 else min(sold / bought, 1.0)

    def position_imbalance_pct(self) -> float:
        """Fração (0..1): (maior - menor exposição) / exposição total."""
        ex = [self.exposure(s) for s in self.positions]
        tot = sum(ex)
        return 0.0 if tot <= 0 or len(ex) < 2 else (max(ex) - min(ex)) / tot

    def snapshot(self, day_start_equity: float, ts: int | None = None) -> PortfolioSchema:
        ts = ts or now_ms()
        eq = self.equity
        positions = [
            PositionSchema(
                symbol=s, ts=ts, qty=p.qty, avg_price=p.avg_cost,
                mark_price=self.marks.get(s, p.avg_cost),
                notional_usd=self.exposure(s),
                unrealized_pnl_usd=p.unrealized(self.marks.get(s, p.avg_cost)),
                realized_pnl_usd=p.realized_pnl,
                exposure_pct=(self.exposure(s) / eq) if eq > 0 else 0.0,
            )
            for s, p in self.positions.items()
        ]
        pnls = self.trade_pnls
        hours = max((ts - self.started_ms) / 3_600_000, 1e-9)
        return PortfolioSchema(
            ts=ts, mode=self.mode, cash_usd=self.cash, equity_usd=eq,
            starting_equity_usd=self.initial_capital,
            day_start_equity_usd=day_start_equity or self.initial_capital,
            realized_pnl_usd=self.realized_pnl, unrealized_pnl_usd=self.unrealized_pnl,
            positions=positions,
            matched_inventory_pct=self.matched_inventory_pct(),
            position_imbalance_pct=self.position_imbalance_pct(),
            trades_count=len(pnls),
            win_rate=(sum(1 for x in pnls if x > 0) / len(pnls)) if pnls else 0.0,
            avg_trade_pnl_usd=statistics.fmean(pnls) if pnls else 0.0,
            median_trade_pnl_usd=statistics.median(pnls) if pnls else 0.0,
            trades_per_hour=len(pnls) / hours,
        )
