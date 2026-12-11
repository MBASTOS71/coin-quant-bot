"""Ordem de trabalho (estado mutável interno) da execução.

Os enums e os modelos publicados (`Order`, `Fill`) vêm de engine/schemas.py.
`WorkingOrder` guarda o que a execução precisa e não faz parte do contrato
(quantidade executada, preço médio, edge esperado) e converte para
`schemas.Order` com `to_schema()`.
"""
from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field

from engine.schemas import Order, OrderStatus, OrderType, Side, TradeMode

_ids = itertools.count(1)


def now_ms() -> int:
    return int(time.time() * 1000)


def _next_id() -> str:
    return f"P{int(time.time())}-{next(_ids):06d}"


DONE = (OrderStatus.FILLED, OrderStatus.CANCELED, OrderStatus.REJECTED)


@dataclass
class WorkingOrder:
    symbol: str
    side: Side
    qty: float = 0.0                    # 0 em BUY => o risco dimensiona
    type: OrderType = OrderType.MARKET
    price: float | None = None          # limite (LIMIT / LIMIT_MAKER)
    expected_edge_bps: float = 0.0      # edge estimado pelo motor
    reason: str = ""                    # texto para o Decision Trace
    signal_ts: int | None = None
    client_id: str | None = None
    id: str = field(default_factory=_next_id)
    ts: int = field(default_factory=now_ms)
    status: OrderStatus = OrderStatus.NEW
    mode: TradeMode = TradeMode.PAPER
    filled_qty: float = 0.0
    avg_price: float = 0.0
    fee_paid: float = 0.0
    reject_reason: str = ""

    @property
    def remaining(self) -> float:
        return max(self.qty - self.filled_qty, 0.0)

    @property
    def is_done(self) -> bool:
        return self.status in DONE

    def to_schema(self, ref_price: float | None = None) -> Order:
        px = self.price if self.price is not None else (self.avg_price or ref_price or 0.0)
        reason = self.reject_reason or self.reason or None
        return Order(
            id=self.id, client_id=self.client_id, symbol=self.symbol, ts=self.ts,
            side=self.side, type=self.type, qty=self.qty, price=self.price,
            notional_usd=self.qty * px, status=self.status, mode=self.mode,
            signal_ts=self.signal_ts, reason=reason,
        )
