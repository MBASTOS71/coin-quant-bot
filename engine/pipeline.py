"""Pipeline do engine: dados de mercado -> motor quant -> risco -> paper broker -> bus.

``engine/main.py`` chama ``build_pipeline(settings, bus)`` e entrega cada
``MarketEvent`` (book/trade/tick, sem throttle) em ``await on_event(ev)``.

    book  -> OrderBook local -> broker.on_book (ordens LIMIT abertas)
          -> risk.on_equity (perda diária) -> estratégia (Kalman/Edge/inventário)
          -> OrderIntent -> OrderQueue.process (RiskManager + PaperBroker)
    trade -> broker.on_trade + VWAP da estratégia

Publica no bus (ver docs/ws-protocol.md): ``kalman`` (≤10 Hz/símbolo),
``signal`` (≤4 Hz/símbolo), ``trace`` (todas as decisões relevantes),
``order``/``fill``/``risk`` (eventos da fila), ``portfolio`` e ``risk`` (1 Hz) e
``analytics`` (1 Hz: bowtie, ACF, VWAP, hedge). Os throttles usam o relógio do
evento, então replay acelerado se comporta igual ao ao vivo.

Segurança: recusa iniciar se ``settings.is_live`` (só PAPER nesta versão).
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from pydantic import BaseModel

from engine.config import Settings
from engine.connectors.orderbook import OrderBook
from engine.execution.order_queue import OrderQueue
from engine.markets import load_market_filters
from engine.execution.paper_broker import PaperBroker
from engine.execution.portfolio import Portfolio as BrokerPortfolio
from engine.execution.types import WorkingOrder
from engine.risk.manager import RiskManager
from engine.schemas import Fill, OrderBookL2, OrderType, Trade, TradeMode
from engine.strategy.continuous import ContinuousStrategy, StrategyConfig
from engine.trace.decision_trace import DecisionTrace

log = logging.getLogger("engine.pipeline")

RATES_MS = {"kalman": 100, "signal": 250, "portfolio": 1000, "risk": 1000, "analytics": 1000}


class QuantPipeline:
    def __init__(self, settings: Settings, bus: Any = None, filters: Optional[dict] = None):
        if settings.is_live:
            raise RuntimeError("pipeline só opera em PAPER: live broker bloqueado nesta versão")
        self.s = settings
        self.bus = bus
        self.trace = DecisionTrace()
        self.strategy = ContinuousStrategy(StrategyConfig.from_settings(settings), self.trace)
        self.filters = filters if filters is not None else load_market_filters(settings)
        self.portfolio = BrokerPortfolio(cash=settings.paper_starting_capital, mode=TradeMode.PAPER)
        self.books: dict[str, OrderBook] = {}
        self.broker = PaperBroker(self.portfolio, self.filters, settings.taker_fee_bps,
                                  settings.maker_fee_bps, on_fill=self._on_fill)
        self.risk = RiskManager(settings, self.filters)
        self.queue = OrderQueue(self.broker, self.risk, self.books, on_event=self._emit,
                                symbol_cooldown_ms=2000)
        self.trace.subscribe(lambda e: self._emit("trace", e))
        self._out: list[tuple[str, BaseModel | dict, Optional[str]]] = []
        self._last_pub: dict[tuple[str, str], int] = {}
        self._last_kill_sync = 0
        self.now_ms = 0
        self._maker_open: dict[str, tuple[str, int]] = {}

    # ------------------------------------------------------------ saída
    def _emit(self, topic: str, model: BaseModel | dict, symbol: Optional[str] = None) -> None:
        sym = symbol if symbol is not None else getattr(model, "symbol", None)
        self._out.append((topic, model, sym))

    def _due(self, topic: str, key: str, ts: int) -> bool:
        k = (topic, key)
        if ts - self._last_pub.get(k, -10**15) >= RATES_MS[topic]:
            self._last_pub[k] = ts
            return True
        return False

    async def _flush(self) -> None:
        out, self._out = self._out, []
        if self.bus is None:
            return
        for topic, model, sym in out:
            try:
                await self.bus.publish(topic, model, sym)
            except Exception:  # publicação nunca derruba o motor
                log.exception("falha ao publicar %s", topic)

    # ------------------------------------------------------------ execução
    def _on_fill(self, f: Fill, order: WorkingOrder) -> None:
        fee_bps = f.fee_usd / f.notional_usd * 1e4 if f.notional_usd else None
        self.strategy.on_fill(f.symbol, f.side, f.qty, f.price, f.ts, fee_bps)

    def _submit(self, intent, ts: int) -> None:
        # modo maker: só ENTRADAS ficam paradas no melhor bid (post-only); saídas e stops
        # continuam a mercado, para nunca ficar preso numa posição perdedora
        book = self.books.get(intent.symbol)
        maker = (getattr(self.s, "order_mode", "taker") == "maker" and intent.side.value == "BUY"
                 and not intent.flatten and book is not None and book.best_bid)
        wo = WorkingOrder(
            intent.symbol, intent.side, qty=intent.qty,
            type=OrderType.LIMIT_MAKER if maker else OrderType.MARKET,
            price=book.best_bid if maker else None,
            expected_edge_bps=intent.edge_bps, reason=intent.reason, signal_ts=intent.ts, ts=ts,
        )
        order = self.queue.process(wo, now=ts)
        if maker and not order.is_done and order.filled_qty <= 0:
            self._maker_open[intent.symbol] = (order.id, ts + int(self.s.maker_timeout_s * 1000))
            return
        if order.filled_qty <= 0:
            self.strategy.on_reject(intent.symbol, ts, order.reject_reason or order.status.value)

    def _expire_makers(self, ts: int) -> None:
        for sym, (oid, deadline) in list(self._maker_open.items()):
            o = self.broker.open_orders.get(oid)
            if o is None:  # executou (fill já repassado à estratégia) ou foi cancelada
                del self._maker_open[sym]
            elif ts >= deadline:
                filled = o.filled_qty
                self.queue.cancel(oid)
                del self._maker_open[sym]
                if filled <= 0:
                    self.strategy.on_reject(sym, ts, f"maker não executou em {self.s.maker_timeout_s:g}s")

    # ------------------------------------------------------------ eventos
    async def on_event(self, ev) -> None:
        try:
            if ev.topic == "book":
                await self._on_book(ev.data)
            elif ev.topic == "trade":
                self._on_trade(ev.data)
        except Exception:
            log.exception("erro no pipeline (%s %s)", ev.topic, getattr(ev, "symbol", "?"))
        await self._flush()

    async def _on_book(self, ob: OrderBookL2) -> None:
        sym, ts = ob.symbol, ob.ts
        self.now_ms = ts
        book = self.books.get(sym)
        if book is None:
            book = self.books[sym] = OrderBook(sym)
        book.apply_snapshot([(l.price, l.qty) for l in ob.bids], [(l.price, l.qty) for l in ob.asks],
                            ob.last_update_id or 0, ts)
        if not book.is_valid():
            return
        self.broker.on_book(book)
        if self._maker_open:
            self._expire_makers(ts)

        # kill switch: Redis coin:kill (1 Hz) + perda diária do RiskManager
        if self.bus is not None and ts - self._last_kill_sync >= 1000:
            self._last_kill_sync = ts
            try:
                await self.queue.sync_kill_from_bus(self.bus)
            except Exception:
                log.exception("falha ao ler coin:kill")
        self.risk.on_equity(self.portfolio.equity, ts)
        self.queue.check_kill_switch()
        self.strategy.set_external_kill(self.risk.kill_switch.tripped)

        intent = self.strategy.on_book(ob)
        if intent is not None:
            self._submit(intent, ts)
        self._publish_periodic(sym, ts)

    def _on_trade(self, t: Trade) -> None:
        book = self.books.get(t.symbol)
        self.broker.on_trade(t, book.mid if book else None)
        self.strategy.on_trade(t.symbol, t.ts, t.price, t.qty)

    def _publish_periodic(self, sym: str, ts: int) -> None:
        if self._due("kalman", sym, ts):
            k = self.strategy.kalman_state(sym)
            if k is not None:
                self._emit("kalman", k, sym)
        if self._due("signal", sym, ts):
            sig = self.strategy.signal(sym)
            if sig is not None:
                self._emit("signal", sig, sym)
        if self._due("portfolio", "_", ts):
            self._emit("portfolio", self.portfolio_snapshot(), None)
        if self._due("risk", "_", ts):
            self._emit("risk", self.risk.state(self.portfolio, ts), None)
        if self._due("analytics", "_", ts):
            self._emit("analytics", {"ts": ts, **self.strategy.analytics()}, None)

    # ------------------------------------------------------------ snapshots
    def portfolio_snapshot(self):
        """Portfolio do broker (fonte da verdade) com as métricas do motor."""
        snap = self.portfolio.snapshot(self.risk.daily.start_equity or self.s.paper_starting_capital, self.now_ms or None)
        perf = self.strategy.perf.summary()
        # trades/h pelo relógio do evento (o do broker usa o relógio de parede)
        snap.trades_per_hour = perf["trades_per_hour"]
        return snap


def build_pipeline(settings: Settings, bus: Any = None) -> QuantPipeline:
    p = QuantPipeline(settings, bus)
    log.info("pipeline quant ativo: %s | edge>=%gx custo ida+volta | hedge=%s",
             ",".join(settings.symbols), settings.edge_cost_multiplier, settings.hedge_enabled)
    return p
