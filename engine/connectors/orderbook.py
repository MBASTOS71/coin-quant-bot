"""Livro de ofertas L2 local com métricas de microestrutura."""
from __future__ import annotations

from dataclasses import dataclass, field

from engine.schemas import OrderBookL2, PriceLevel


@dataclass
class OrderBook:
    symbol: str
    bids: list[tuple[float, float]] = field(default_factory=list)  # desc
    asks: list[tuple[float, float]] = field(default_factory=list)  # asc
    last_update_id: int = 0
    ts: int = 0  # ms UTC do último update

    def apply_snapshot(
        self,
        bids: list[tuple[float, float]],
        asks: list[tuple[float, float]],
        update_id: int = 0,
        ts: int = 0,
    ) -> None:
        self.bids = sorted(((p, q) for p, q in bids if q > 0), key=lambda x: -x[0])
        self.asks = sorted(((p, q) for p, q in asks if q > 0), key=lambda x: x[0])
        self.last_update_id = update_id
        self.ts = ts

    def apply_diff(
        self,
        bids: list[tuple[float, float]],
        asks: list[tuple[float, float]],
        update_id: int,
        ts: int = 0,
    ) -> None:
        """Aplica um diff incremental (qty 0 remove o nível)."""
        b = dict(self.bids)
        a = dict(self.asks)
        for p, q in bids:
            if q == 0:
                b.pop(p, None)
            else:
                b[p] = q
        for p, q in asks:
            if q == 0:
                a.pop(p, None)
            else:
                a[p] = q
        self.apply_snapshot(list(b.items()), list(a.items()), update_id, ts)

    # ---- métricas ----
    @property
    def best_bid(self) -> float | None:
        return self.bids[0][0] if self.bids else None

    @property
    def best_ask(self) -> float | None:
        return self.asks[0][0] if self.asks else None

    @property
    def mid(self) -> float | None:
        if not self.bids or not self.asks:
            return None
        return (self.bids[0][0] + self.asks[0][0]) / 2.0

    @property
    def spread_bps(self) -> float | None:
        m = self.mid
        if m is None:
            return None
        return (self.asks[0][0] - self.bids[0][0]) / m * 1e4

    @property
    def microprice(self) -> float | None:
        """Mid ponderado pelo desbalanço do topo do livro."""
        if not self.bids or not self.asks:
            return None
        (pb, qb), (pa, qa) = self.bids[0], self.asks[0]
        tot = qb + qa
        if tot <= 0:
            return self.mid
        return (pb * qa + pa * qb) / tot

    def imbalance(self, depth: int = 5) -> float:
        """(bid_vol - ask_vol) / (bid_vol + ask_vol) nos N primeiros níveis."""
        bv = sum(q for _, q in self.bids[:depth])
        av = sum(q for _, q in self.asks[:depth])
        tot = bv + av
        return 0.0 if tot == 0 else (bv - av) / tot

    def is_valid(self) -> bool:
        return bool(self.bids and self.asks and self.bids[0][0] < self.asks[0][0])

    # ---- contrato ----
    def to_schema(self, depth: int = 20) -> OrderBookL2:
        return OrderBookL2(
            symbol=self.symbol, ts=self.ts, last_update_id=self.last_update_id,
            bids=[PriceLevel(price=p, qty=q) for p, q in self.bids[:depth]],
            asks=[PriceLevel(price=p, qty=q) for p, q in self.asks[:depth]],
        )

    @classmethod
    def from_schema(cls, ob: OrderBookL2) -> "OrderBook":
        book = cls(ob.symbol)
        book.apply_snapshot([(l.price, l.qty) for l in ob.bids],
                            [(l.price, l.qty) for l in ob.asks],
                            ob.last_update_id or 0, ob.ts)
        return book
