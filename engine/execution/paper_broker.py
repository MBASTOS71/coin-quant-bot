"""Paper broker: executa ordens simuladas contra o livro real da Binance.

Modelo de execução:
  - MARKET: varre os níveis do livro como taker, até o preço-limite de
    proteção de slippage vindo do risco; o que não cabe é cancelado (nunca
    executa além do que o livro mostra).
  - LIMIT (GTC): a parte que cruza o livro executa como taker no ato; o resto
    fica aberto e executa como maker quando um trade real atravessa o preço
    (estritamente melhor) ou o lado oposto do livro cruza o limite. Trade no
    mesmo preço executa no máximo a quantidade negociada (fila conservadora).
  - LIMIT_MAKER (post-only): rejeitada se cruzar o livro; senão como LIMIT.
  - Taxas Binance Spot (maker/taker em bps) cobradas em USDT.
  - Quantidades arredondadas pelo stepSize do par; compra nunca gasta mais
    que o caixa (spot, sem alavancagem).
"""
from __future__ import annotations

import logging
from typing import Callable

from engine.connectors.exchange_info import SymbolFilters
from engine.connectors.orderbook import OrderBook
from engine.schemas import FeedEventKind, Fill, OrderStatus, OrderType, Side, Trade

from .portfolio import Portfolio
from .types import WorkingOrder, now_ms

log = logging.getLogger(__name__)

FillHandler = Callable[[Fill, WorkingOrder], None]


class PaperBroker:
    mode = "PAPER"

    def __init__(self, portfolio: Portfolio, filters: dict[str, SymbolFilters],
                 taker_fee_bps: float = 10.0, maker_fee_bps: float = 10.0,
                 on_fill: FillHandler | None = None) -> None:
        self.portfolio = portfolio
        self.filters = filters
        self.taker_fee = taker_fee_bps / 1e4
        self.maker_fee = maker_fee_bps / 1e4
        self.on_fill = on_fill
        self.open_orders: dict[str, WorkingOrder] = {}
        self.fills: list[Fill] = []

    # ---------------------------------------------------------------- helpers
    def _record(self, order: WorkingOrder, price: float, qty: float, is_maker: bool,
                ref_mid: float, ts: int) -> Fill | None:
        flt = self.filters.get(order.symbol)
        if flt:
            qty = flt.round_qty(qty)
        if qty <= 0:
            return None
        fee_rate = self.maker_fee if is_maker else self.taker_fee
        if order.side == Side.BUY:
            max_qty = self.portfolio.cash / (price * (1 + fee_rate))
            if qty > max_qty:
                qty = flt.round_qty(max_qty) if flt else max_qty
                if qty <= 0:
                    return None
        else:
            held = self.portfolio.pos(order.symbol).qty
            qty = min(qty, held)
            if qty <= 0:
                return None
        sign = 1 if order.side == Side.BUY else -1
        slip = sign * (price - ref_mid) / ref_mid * 1e4 if ref_mid else 0.0
        notional = price * qty
        fill = Fill(
            order_id=order.id, symbol=order.symbol, ts=ts, side=order.side,
            price=price, qty=qty, notional_usd=notional, fee_usd=notional * fee_rate,
            slippage_bps=slip, latency_ms=float(ts - order.ts) if order.ts else None,
            is_maker=is_maker, mode=order.mode,
            kind=FeedEventKind.BUY if order.side == Side.BUY else FeedEventKind.SELL,
        )
        pnl = self.portfolio.apply_fill(fill)
        if order.side == Side.SELL:
            fill.realized_pnl_usd = pnl
        self.portfolio.mark(order.symbol, ref_mid or price)
        tot = order.filled_qty + qty
        order.avg_price = (order.avg_price * order.filled_qty + price * qty) / tot
        order.filled_qty = tot
        order.fee_paid += fill.fee_usd
        order.status = (OrderStatus.FILLED if order.remaining <= 1e-12
                        else OrderStatus.PARTIALLY_FILLED)
        self.fills.append(fill)
        if self.on_fill:
            self.on_fill(fill, order)
        return fill

    def _sweep(self, order: WorkingOrder, book: OrderBook, limit: float | None,
               ts: int) -> list[Fill]:
        levels = book.asks if order.side == Side.BUY else book.bids
        mid = book.mid or 0.0
        out: list[Fill] = []
        for price, size in list(levels):
            if order.remaining <= 1e-12:
                break
            if limit is not None and (
                (order.side == Side.BUY and price > limit + 1e-12)
                or (order.side == Side.SELL and price < limit - 1e-12)
            ):
                break
            f = self._record(order, price, min(size, order.remaining), False, mid, ts)
            if f is None:
                break
            out.append(f)
        return out

    @staticmethod
    def _reject(order: WorkingOrder, reason: str) -> list[Fill]:
        order.status = OrderStatus.REJECTED
        order.reject_reason = reason
        return []

    # -------------------------------------------------------------------- API
    def submit(self, order: WorkingOrder, book: OrderBook,
               limit_price: float | None = None, now: int | None = None) -> list[Fill]:
        """Executa ou coloca a ordem. `limit_price` = proteção de slippage."""
        now = now_ms() if now is None else now
        if not book.is_valid():
            return self._reject(order, "livro inválido")
        if order.qty <= 0:
            return self._reject(order, "quantidade zero")

        if order.type == OrderType.MARKET:
            order.status = OrderStatus.QUEUED
            fills = self._sweep(order, book, limit_price, now)
            if not order.is_done:
                order.status = OrderStatus.CANCELED  # resto além da proteção
            return fills

        if order.price is None:
            return self._reject(order, f"{order.type.value} sem preço")
        if order.type == OrderType.LIMIT_MAKER:
            crosses = (order.side == Side.BUY and order.price >= book.best_ask) or \
                      (order.side == Side.SELL and order.price <= book.best_bid)
            if crosses:
                return self._reject(order, "LIMIT_MAKER cruzaria o livro")
        order.status = OrderStatus.QUEUED
        fills = self._sweep(order, book, order.price, now)  # parte marketable
        if not order.is_done:
            self.open_orders[order.id] = order
        return fills

    def cancel(self, order_id: str) -> WorkingOrder | None:
        o = self.open_orders.pop(order_id, None)
        if o is not None:
            o.status = OrderStatus.CANCELED
        return o

    def cancel_all(self) -> list[WorkingOrder]:
        return [o for o in (self.cancel(i) for i in list(self.open_orders)) if o]

    # ------------------------------------------------------- eventos de mercado
    def on_book(self, book: OrderBook) -> list[Fill]:
        if book.mid:
            self.portfolio.mark(book.symbol, book.mid)
        out: list[Fill] = []
        for o in [o for o in self.open_orders.values() if o.symbol == book.symbol]:
            crossed = (
                (o.side == Side.BUY and book.best_ask is not None and book.best_ask < o.price)
                or (o.side == Side.SELL and book.best_bid is not None and book.best_bid > o.price)
            )
            if crossed:
                f = self._record(o, o.price, o.remaining, True, book.mid or o.price,
                                 book.ts or now_ms())
                if f:
                    out.append(f)
            self._cleanup(o)
        return out

    def on_trade(self, trade: Trade, mid: float | None = None) -> list[Fill]:
        out: list[Fill] = []
        for o in [o for o in self.open_orders.values() if o.symbol == trade.symbol]:
            if o.side == Side.BUY and trade.price < o.price:
                qty = o.remaining
            elif o.side == Side.BUY and trade.price == o.price and trade.side == Side.SELL:
                qty = min(o.remaining, trade.qty)
            elif o.side == Side.SELL and trade.price > o.price:
                qty = o.remaining
            elif o.side == Side.SELL and trade.price == o.price and trade.side == Side.BUY:
                qty = min(o.remaining, trade.qty)
            else:
                continue
            f = self._record(o, o.price, qty, True, mid or trade.price, trade.ts)
            if f:
                out.append(f)
            self._cleanup(o)
        return out

    def _cleanup(self, o: WorkingOrder) -> None:
        if o.is_done:
            self.open_orders.pop(o.id, None)
