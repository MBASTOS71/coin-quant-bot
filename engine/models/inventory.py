"""Carteira spot (sem alavancagem), skew de inventário estilo Avellaneda-Stoikov
e métricas de inventário pareado.

Skew A-S (versão horizonte infinito, em log-preço)::

    r = s - q * gamma * sigma^2 * tau

Aqui ``q`` é a fração da posição máxima permitida (0..1 em spot long-only),
``sigma^2`` a variância de log-retorno por segundo e ``tau`` um horizonte fixo
em segundos. O skew em bps desloca o fair para baixo quando estamos comprados:
fica mais difícil comprar mais e mais fácil vender.

Matched Inventory  = custo da qty vendida (pareada com compras) / custo da qty comprada
Position Imbalance = (maior exposição - menor exposição) / exposição total,
                     entre os ativos com posição (mesma definição de engine/execution)
Ambos em fração 0..1, como no contrato publicado.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .types import Side


@dataclass(slots=True)
class Position:
    symbol: str
    qty: float = 0.0
    avg_cost: float = 0.0  # inclui taxa de compra
    bought_qty: float = 0.0
    sold_qty: float = 0.0
    bought_notional: float = 0.0
    sold_notional: float = 0.0
    realized_pnl: float = 0.0
    opened_ts: float | None = None


@dataclass(slots=True)
class FillResult:
    symbol: str
    side: Side
    qty: float
    price: float
    fee: float
    realized_pnl: float  # apenas em vendas (round trip fechado)
    closed_qty: float


@dataclass
class Portfolio:
    """Carteira em USDT. Compounding é natural: o tamanho das ordens é
    proporcional ao ``equity`` corrente, que inclui o lucro realizado."""

    cash: float = 100.0
    positions: dict[str, Position] = field(default_factory=dict)
    fees_paid: float = 0.0
    initial_equity: float = 100.0

    def pos(self, symbol: str) -> Position:
        p = self.positions.get(symbol)
        if p is None:
            p = self.positions[symbol] = Position(symbol)
        return p

    def apply_fill(self, symbol: str, side: Side, qty: float, price: float, fee_bps: float, ts: float) -> FillResult:
        p = self.pos(symbol)
        notional = qty * price
        fee = notional * fee_bps / 1e4
        self.fees_paid += fee
        if side is Side.BUY:
            if notional + fee > self.cash + 1e-9:
                raise ValueError(f"saldo insuficiente: precisa {notional + fee:.4f}, tem {self.cash:.4f}")
            new_qty = p.qty + qty
            p.avg_cost = (p.avg_cost * p.qty + notional + fee) / new_qty
            if p.qty <= 0:
                p.opened_ts = ts
            p.qty = new_qty
            p.bought_qty += qty
            p.bought_notional += notional
            self.cash -= notional + fee
            return FillResult(symbol, side, qty, price, fee, 0.0, 0.0)
        # SELL (spot: nunca abaixo de zero)
        if qty > p.qty + 1e-12:
            raise ValueError(f"venda {qty} > posição {p.qty} (spot sem short)")
        pnl = qty * price - fee - qty * p.avg_cost
        p.qty -= qty
        if p.qty <= 1e-12:
            p.qty = 0.0
            p.avg_cost = 0.0
            p.opened_ts = None
        p.sold_qty += qty
        p.sold_notional += notional
        p.realized_pnl += pnl
        self.cash += notional - fee
        return FillResult(symbol, side, qty, price, fee, pnl, qty)

    # ------------------------------------------------------------------
    def equity(self, marks: dict[str, float]) -> float:
        return self.cash + sum(p.qty * marks.get(s, p.avg_cost) for s, p in self.positions.items())

    def exposure(self, symbol: str, mark: float) -> float:
        return self.pos(symbol).qty * mark

    def realized_pnl(self) -> float:
        return sum(p.realized_pnl for p in self.positions.values())

    def unrealized_pnl(self, marks: dict[str, float]) -> float:
        return sum(p.qty * (marks.get(s, p.avg_cost) - p.avg_cost) for s, p in self.positions.items())

    def matched_inventory(self) -> float:
        bought = sold = 0.0
        for p in self.positions.values():
            if p.bought_qty <= 0:
                continue
            avg_buy = p.bought_notional / p.bought_qty
            bought += p.bought_notional
            sold += min(p.sold_qty, p.bought_qty) * avg_buy
        return sold / bought if bought > 0 else 0.0

    def position_imbalance(self, marks: dict[str, float]) -> float:
        ex = [p.qty * marks.get(s, p.avg_cost) for s, p in self.positions.items() if p.qty > 0]
        tot = sum(ex)
        if tot <= 0:
            return 0.0
        return 1.0 if len(ex) == 1 else (max(ex) - min(ex)) / tot


@dataclass(slots=True)
class SkewConfig:
    gamma: float = 0.5  # aversão a risco
    tau_s: float = 3600.0  # horizonte do inventário
    max_skew_bps: float = 25.0


def inventory_skew_bps(q_frac: float, sigma2_per_s: float, cfg: SkewConfig) -> float:
    """Deslocamento (bps) a aplicar ao fair. Negativo quando comprado."""
    skew = -q_frac * cfg.gamma * sigma2_per_s * cfg.tau_s * 1e4
    return max(-cfg.max_skew_bps, min(cfg.max_skew_bps, skew))
