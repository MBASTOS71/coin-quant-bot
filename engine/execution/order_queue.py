"""Fila de ordens: serializa intenções do motor -> risco -> broker.

Cada passo publica eventos do contrato via `on_event(topic, model)`:
  - "order"  -> schemas.Order (aceita, rejeitada, cancelada)
  - "fill"   -> schemas.Fill
  - "trace"  -> schemas.DecisionTraceEntry (com os RuleCheck do risco)
  - "risk"   -> schemas.RiskState (quando o kill switch muda)

Plugue `on_event` em `Bus.publish(topic, model, symbol)` no runner do engine.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
from typing import Callable

from pydantic import BaseModel

from engine.connectors.orderbook import OrderBook
from engine.risk.manager import RiskDecision, RiskManager
from engine.schemas import Action, DecisionTraceEntry, Fill, OrderStatus, Side

from .paper_broker import PaperBroker
from .types import WorkingOrder, now_ms

log = logging.getLogger(__name__)

EventHandler = Callable[[str, BaseModel], None]
_trace_ids = itertools.count(1)


class OrderQueue:
    def __init__(
        self,
        broker: PaperBroker,
        risk: RiskManager,
        books: dict[str, OrderBook],
        on_event: EventHandler | None = None,
        min_interval_ms: int = 200,      # ritmo global entre ordens
        symbol_cooldown_ms: int = 2000,  # anti-flip por par
        max_book_age_ms: int = 3000,     # não opera com livro defasado
    ) -> None:
        self.broker = broker
        self.risk = risk
        self.books = books
        self.on_event = on_event
        self.min_interval_ms = min_interval_ms
        self.symbol_cooldown_ms = symbol_cooldown_ms
        self.max_book_age_ms = max_book_age_ms
        self._q: asyncio.Queue[WorkingOrder] = asyncio.Queue(maxsize=256)
        self._last_any = 0
        self._last_sym: dict[str, int] = {}
        self._kill_seen = False
        self.wire_broker()

    def wire_broker(self) -> None:
        """Encadeia o callback de fill do broker (refeito ao restaurar estado salvo)."""
        prev = self.broker.on_fill

        def _on_fill(f: Fill, o: WorkingOrder) -> None:
            if prev:
                prev(f, o)
            self._emit("fill", f)
            self._emit("order", o.to_schema())
            self.risk.on_equity(self.broker.portfolio.equity, f.ts)
            self.check_kill_switch()

        self.broker.on_fill = _on_fill

    # --------------------------------------------------------------- eventos
    def _emit(self, topic: str, model: BaseModel) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event(topic, model)
        except Exception:  # o trace nunca derruba a execução
            log.exception("on_event falhou (%s)", topic)

    def _trace(self, order: WorkingOrder, action: Action, msg: str,
               dec: RiskDecision | None = None, ts: int | None = None) -> None:
        book = self.books.get(order.symbol)
        self._emit("trace", DecisionTraceEntry(
            id=f"T{next(_trace_ids):08d}", ts=ts or now_ms(), symbol=order.symbol,
            action=action, message=msg,
            best_bid=book.best_bid if book else None,
            best_ask=book.best_ask if book else None,
            edge_bps=order.expected_edge_bps,
            threshold_bps=dec.threshold_bps if dec else None,
            inventory_qty=self.broker.portfolio.pos(order.symbol).qty,
            checks=dec.checks if dec else [], order_id=order.id,
        ))

    def _reject(self, order: WorkingOrder, reason: str,
                dec: RiskDecision | None = None, now: int | None = None) -> WorkingOrder:
        order.status = OrderStatus.REJECTED
        order.reject_reason = reason
        self._emit("order", order.to_schema())
        self._trace(order, Action.BLOCKED,
                    f"{order.side.value} {order.symbol} bloqueada: {reason}", dec, now)
        return order

    def check_kill_switch(self) -> None:
        ks = self.risk.kill_switch
        if ks.tripped and not self._kill_seen:
            self._kill_seen = True
            for o in self.broker.cancel_all():
                self._emit("order", o.to_schema())
            self._emit("risk", self.risk.state(self.broker.portfolio))
        elif not ks.tripped and self._kill_seen:
            self._kill_seen = False
            self._emit("risk", self.risk.state(self.broker.portfolio))

    async def sync_kill_from_bus(self, bus) -> None:
        """Espelha a chave Redis `coin:kill` (POST /risk/kill) no kill switch."""
        if await bus.kill_active():
            self.risk.kill_switch.trip("kill switch acionado via API")
        self.check_kill_switch()

    # ------------------------------------------------------------ processamento
    def process(self, order: WorkingOrder, now: int | None = None) -> WorkingOrder:
        """Processa uma ordem de forma síncrona (usado pelo worker e testes)."""
        now = now_ms() if now is None else now
        self.check_kill_switch()
        book = self.books.get(order.symbol)
        if book is None:
            return self._reject(order, "par sem livro", now=now)
        if book.ts and now - book.ts > self.max_book_age_ms:
            return self._reject(order, f"livro defasado ({now - book.ts} ms)", now=now)
        last = self._last_sym.get(order.symbol)
        if last is not None and now - last < self.symbol_cooldown_ms:
            return self._reject(order, "cooldown do par", now=now)

        dec = self.risk.check(order, book, self.broker.portfolio,
                              open_orders=len(self.broker.open_orders), now=now)
        self.check_kill_switch()
        if not dec.approved:
            return self._reject(order, dec.reason, dec, now)

        order.qty = dec.qty
        order.ts = now
        self._last_sym[order.symbol] = now
        self._last_any = now
        action = Action.BUY if order.side == Side.BUY else Action.SELL
        self._trace(order, action,
                    f"{order.side.value} {order.qty:g} {order.symbol} {order.type.value} "
                    f"edge {order.expected_edge_bps:.1f} bps"
                    + (f" | {order.reason}" if order.reason else ""), dec, now)
        self._emit("order", order.to_schema(book.mid))
        self.broker.submit(order, book, dec.limit_price, now)
        if order.status in (OrderStatus.CANCELED, OrderStatus.REJECTED):
            self._emit("order", order.to_schema(book.mid))
        return order

    def cancel(self, order_id: str) -> bool:
        o = self.broker.cancel(order_id)
        if o:
            self._emit("order", o.to_schema())
        return o is not None

    # -------------------------------------------------------------- async API
    async def submit(self, order: WorkingOrder) -> None:
        await self._q.put(order)

    async def run(self) -> None:
        while True:
            order = await self._q.get()
            try:
                wait = (self.min_interval_ms - (now_ms() - self._last_any)) / 1000
                if wait > 0:
                    await asyncio.sleep(wait)
                self.process(order)
            except Exception as e:
                log.exception("erro processando ordem")
                self._reject(order, f"erro interno: {e}")
            finally:
                self._q.task_done()
