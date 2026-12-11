"""Fachada de execução para o pipeline do motor (engine/pipeline.py).

Uso típico:

    exe = PaperExecution.from_settings(settings, on_event=publish)
    async for ev in source.stream():
        exe.on_market(ev.topic, ev.data)          # livro/trades -> fills maker, marks
        sig = model.update(...)                     # motor quant
        if sig.action == Action.BUY:
            exe.buy(sig.symbol, sig.edge_buy_bps, reason="fair>ask", signal_ts=sig.ts)
        elif sig.action in (Action.SELL, Action.FLATTEN):
            exe.sell(sig.symbol, reason="fair<bid")
    # 1 Hz: exe.heartbeat() -> publica portfolio + risk e checa perda diária

`on_event(topic, model)` recebe order/fill/trace/risk/portfolio do contrato,
pronto para `Bus.publish(topic, model)`.
"""
from __future__ import annotations

from typing import Callable

from pydantic import BaseModel

from engine.config import Settings
from engine.connectors.exchange_info import DEFAULT_FILTERS, SymbolFilters, load_filters
from engine.connectors.orderbook import OrderBook
from engine.risk.kill_switch import KillSwitch
from engine.risk.manager import RiskManager
from engine.schemas import (OrderBookL2, OrderType, Portfolio as PortfolioSchema,
                            RiskState, Side, Trade, TradeMode)

from .live_broker import live_gate_failures
from .order_queue import OrderQueue
from .paper_broker import PaperBroker
from .portfolio import Portfolio
from .types import WorkingOrder, now_ms

EventHandler = Callable[[str, BaseModel], None]


class PaperExecution:
    def __init__(self, settings: Settings, filters: dict[str, SymbolFilters],
                 on_event: EventHandler | None = None,
                 books: dict[str, OrderBook] | None = None,
                 kill_switch: KillSwitch | None = None, **queue_kwargs) -> None:
        if not live_gate_failures(settings):
            raise RuntimeError("PaperExecution não roda com LIVE liberado")
        self.s = settings
        self.on_event = on_event
        self.books = books if books is not None else {
            sym: OrderBook(sym) for sym in settings.symbols}
        self.portfolio = Portfolio(cash=settings.paper_starting_capital,
                                   mode=TradeMode.PAPER)
        self.broker = PaperBroker(self.portfolio, filters,
                                  settings.taker_fee_bps, settings.maker_fee_bps)
        self.risk = RiskManager(settings, filters, kill_switch)
        self.queue = OrderQueue(self.broker, self.risk, self.books,
                                on_event=self._emit, **queue_kwargs)

    @classmethod
    def from_settings(cls, settings: Settings, on_event: EventHandler | None = None,
                      fetch_filters: bool = True, **kw) -> "PaperExecution":
        """`fetch_filters=False` usa os filtros embutidos (testes/offline)."""
        if fetch_filters:
            filters = load_filters(settings.symbols)
        else:
            filters = {sym: DEFAULT_FILTERS[sym] for sym in settings.symbols
                       if sym in DEFAULT_FILTERS}
        return cls(settings, filters, on_event, **kw)

    def _emit(self, topic: str, model: BaseModel) -> None:
        if self.on_event:
            self.on_event(topic, model)
        if topic == "fill":
            self._emit("portfolio", self.portfolio_snapshot())

    # ------------------------------------------------------------- mercado
    def on_market(self, topic: str, data) -> None:
        if topic == "book" and isinstance(data, OrderBookL2):
            book = self.books.setdefault(data.symbol, OrderBook(data.symbol))
            if book is not data:
                book.apply_snapshot([(l.price, l.qty) for l in data.bids],
                                    [(l.price, l.qty) for l in data.asks],
                                    data.last_update_id or 0, data.ts)
            self.broker.on_book(book)
        elif topic == "trade" and isinstance(data, Trade):
            book = self.books.get(data.symbol)
            self.broker.on_trade(data, book.mid if book else None)

    # -------------------------------------------------------------- ordens
    def submit(self, order: WorkingOrder, now: int | None = None) -> WorkingOrder:
        return self.queue.process(order, now)

    def buy(self, symbol: str, edge_bps: float, reason: str = "",
            notional_usd: float | None = None, price: float | None = None,
            post_only: bool = False, signal_ts: int | None = None,
            now: int | None = None) -> WorkingOrder:
        """Compra. Sem notional, o risco dimensiona (20% do equity, compounding)."""
        book = self.books.get(symbol)
        ref = price or (book.best_ask if book else None)
        qty = notional_usd / ref if notional_usd and ref else 0.0
        otype = OrderType.MARKET if price is None else (
            OrderType.LIMIT_MAKER if post_only else OrderType.LIMIT)
        return self.submit(WorkingOrder(symbol, Side.BUY, qty=qty, type=otype,
                                        price=price, expected_edge_bps=edge_bps,
                                        reason=reason, signal_ts=signal_ts), now)

    def sell(self, symbol: str, qty: float = 0.0, reason: str = "",
             price: float | None = None, post_only: bool = False,
             signal_ts: int | None = None, now: int | None = None) -> WorkingOrder:
        """Vende (qty 0 = posição inteira). Spot: nunca abre short."""
        otype = OrderType.MARKET if price is None else (
            OrderType.LIMIT_MAKER if post_only else OrderType.LIMIT)
        return self.submit(WorkingOrder(symbol, Side.SELL, qty=qty, type=otype,
                                        price=price, reason=reason,
                                        signal_ts=signal_ts), now)

    def cancel_all(self) -> None:
        for o in self.broker.cancel_all():
            self._emit("order", o.to_schema())

    # ------------------------------------------------------------ estado
    def heartbeat(self, now: int | None = None) -> None:
        """Chamar ~1 Hz: checa perda diária e publica portfolio + risk."""
        now = now or now_ms()
        self.risk.on_equity(self.portfolio.equity, now)
        self.queue.check_kill_switch()
        self._emit("portfolio", self.portfolio_snapshot(now))
        self._emit("risk", self.risk_state(now))

    async def sync_kill_from_bus(self, bus) -> None:
        await self.queue.sync_kill_from_bus(bus)

    def resume(self, token: str) -> None:
        self.risk.kill_switch.resume(token, self.s.kill_resume_token)
        self.queue.check_kill_switch()

    def portfolio_snapshot(self, now: int | None = None) -> PortfolioSchema:
        return self.portfolio.snapshot(self.risk.daily.start_equity, now)

    def risk_state(self, now: int | None = None) -> RiskState:
        return self.risk.state(self.portfolio, now)

    def edge_threshold_bps(self, symbol: str, notional_usd: float | None = None) -> float | None:
        """Edge mínimo (bps) que uma compra a mercado precisa agora: útil p/ Signal."""
        from engine.risk.edge_gate import round_trip_cost_bps
        from engine.risk.sizing import position_cap
        from engine.risk.slippage_guard import estimate_sweep
        book = self.books.get(symbol)
        if not book or not book.is_valid():
            return None
        notional = notional_usd or position_cap(self.portfolio, self.s)
        qty = notional / book.best_ask
        e_in = estimate_sweep(book, Side.BUY, qty)
        e_out = estimate_sweep(book, Side.SELL, qty)
        cost = round_trip_cost_bps(self.s.taker_fee_bps, self.s.taker_fee_bps,
                                   e_in.slippage_bps if e_in else 0.0,
                                   e_out.slippage_bps if e_out else 0.0)
        return self.s.edge_cost_multiplier * cost
