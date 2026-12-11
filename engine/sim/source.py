"""Interface comum das fontes de mercado (live, replay, sintética)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import AsyncIterator, Literal, Protocol, Union

from engine.schemas import OrderBookL2, Tick, Trade

MarketTopic = Literal["book", "trade", "tick"]


@dataclass(slots=True)
class MarketEvent:
    topic: MarketTopic
    data: Union[OrderBookL2, Trade, Tick]

    @property
    def symbol(self) -> str:
        return self.data.symbol

    @property
    def ts(self) -> int:
        return self.data.ts


class MarketSource(Protocol):
    name: str

    def stream(self) -> AsyncIterator[MarketEvent]: ...

    async def close(self) -> None: ...


def tick_from_book(book: OrderBookL2, last: float | None = None) -> Tick:
    return Tick(
        symbol=book.symbol, ts=book.ts,
        bid=book.best_bid, ask=book.best_ask,
        bid_qty=book.bids[0].qty, ask_qty=book.asks[0].qty,
        last=last if last is not None else book.mid,
        mid=book.mid, microprice=book.microprice,
    )
