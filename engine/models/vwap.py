"""VWAP de mercado (janela móvel por tempo) e VWAP das próprias execuções."""
from __future__ import annotations

from collections import deque


class RollingVWAP:
    """VWAP = Σ p_i q_i / Σ q_i sobre os trades dos últimos ``window_s`` segundos."""

    def __init__(self, window_s: float = 300.0):
        self.window_s = window_s
        self._buf: deque[tuple[float, float, float]] = deque()
        self._pq = 0.0
        self._q = 0.0

    def update(self, ts: float, price: float, qty: float) -> float | None:
        self._buf.append((ts, price, qty))
        self._pq += price * qty
        self._q += qty
        cutoff = ts - self.window_s
        while self._buf and self._buf[0][0] < cutoff:
            _, p, q = self._buf.popleft()
            self._pq -= p * q
            self._q -= q
        return self.value

    @property
    def value(self) -> float | None:
        return self._pq / self._q if self._q > 1e-15 else None


class FillVWAP:
    """VWAP acumulado das execuções próprias, separado por lado."""

    def __init__(self) -> None:
        self.buy_pq = self.buy_q = 0.0
        self.sell_pq = self.sell_q = 0.0

    def add(self, side: str, price: float, qty: float) -> None:
        if side == "BUY":
            self.buy_pq += price * qty
            self.buy_q += qty
        else:
            self.sell_pq += price * qty
            self.sell_q += qty

    @property
    def buy(self) -> float | None:
        return self.buy_pq / self.buy_q if self.buy_q else None

    @property
    def sell(self) -> float | None:
        return self.sell_pq / self.sell_q if self.sell_q else None

    @property
    def total(self) -> float | None:
        q = self.buy_q + self.sell_q
        return (self.buy_pq + self.sell_pq) / q if q else None
