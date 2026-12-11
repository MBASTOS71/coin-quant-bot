import asyncio

import pytest

from engine.execution.live_broker import (LiveBroker, LiveTradingBlocked,
                                          live_gate_failures, make_broker)
from engine.execution.order_queue import OrderQueue
from engine.execution.types import WorkingOrder
from engine.schemas import (DecisionTraceEntry, Fill, Order, OrderStatus, RiskState,
                            Side, WsEnvelope)
from engine.bus import envelope

from .conftest import NOON_MS, make_book


@pytest.fixture
def events():
    return []


@pytest.fixture
def queue(broker, risk, events):
    books = {"BTC/USDT": make_book(ts=NOON_MS)}
    return OrderQueue(broker, risk, books, on_event=lambda t, m: events.append((t, m)))


def topics(events):
    return [t for t, _ in events]


def test_approved_order_emits_trace_order_fill(queue, events):
    o = queue.process(WorkingOrder("BTC/USDT", Side.BUY, expected_edge_bps=60,
                                   reason="fair>ask"), now=NOON_MS + 10)
    assert o.status == OrderStatus.FILLED
    t = topics(events)
    assert t[0] == "trace" and "fill" in t and "order" in t
    trace = events[0][1]
    assert isinstance(trace, DecisionTraceEntry) and trace.action.value == "BUY"
    assert all(c.passed for c in trace.checks)
    fill = next(m for k, m in events if k == "fill")
    assert isinstance(fill, Fill)
    # todo evento serializa no envelope do contrato
    for topic, model in events:
        WsEnvelope.model_validate_json(envelope(topic, model))


def test_rejected_order_emits_blocked_trace(queue, events):
    o = queue.process(WorkingOrder("BTC/USDT", Side.BUY, expected_edge_bps=1),
                      now=NOON_MS + 10)
    assert o.status == OrderStatus.REJECTED and "edge" in o.reject_reason
    tr = [m for k, m in events if k == "trace"][0]
    assert tr.action.value == "BLOCKED" and any(not c.passed for c in tr.checks)
    assert [m for k, m in events if k == "order"][0].status == OrderStatus.REJECTED


def test_stale_book_and_cooldown(queue):
    o = queue.process(WorkingOrder("BTC/USDT", Side.BUY, expected_edge_bps=60),
                      now=NOON_MS + 10_000)
    assert "defasado" in o.reject_reason
    queue.process(WorkingOrder("BTC/USDT", Side.BUY, expected_edge_bps=60), now=NOON_MS + 10)
    o2 = queue.process(WorkingOrder("BTC/USDT", Side.SELL), now=NOON_MS + 500)
    assert o2.reject_reason == "cooldown do par"


def test_kill_switch_cancels_open_orders_and_blocks(queue, events, risk):
    from engine.schemas import OrderType
    book = queue.books["BTC/USDT"]
    queue.broker.submit(WorkingOrder("BTC/USDT", Side.BUY, qty=0.0001,
                                     type=OrderType.LIMIT, price=book.best_bid - 100),
                        book, now=NOON_MS)
    risk.kill_switch.trip("manual")
    o = queue.process(WorkingOrder("BTC/USDT", Side.BUY, expected_edge_bps=99),
                      now=NOON_MS + 10)
    assert o.status == OrderStatus.REJECTED and not queue.broker.open_orders
    risk_ev = [m for k, m in events if k == "risk"]
    assert isinstance(risk_ev[0], RiskState) and risk_ev[0].kill_switch


def test_sync_kill_from_bus(queue, risk):
    class FakeBus:
        async def kill_active(self):
            return True
    asyncio.run(queue.sync_kill_from_bus(FakeBus()))
    assert risk.kill_switch.tripped


def test_async_worker_processes_queue(queue, events):
    async def go():
        task = asyncio.create_task(queue.run())
        queue.books["BTC/USDT"].ts = 0  # sem checagem de idade
        await queue.submit(WorkingOrder("BTC/USDT", Side.BUY, expected_edge_bps=60))
        await asyncio.wait_for(queue._q.join(), 2)
        task.cancel()
    asyncio.run(go())
    assert "fill" in topics(events)


# ------------------------------------------------------------- live broker
def test_live_blocked_by_default(settings):
    fails = live_gate_failures(settings)
    assert "DRY_RUN=true" in fails and "LIVE_TRADING!=true" in fails
    with pytest.raises(LiveTradingBlocked):
        LiveBroker(settings)
    assert make_broker(settings, lambda: "paper") == "paper"


def test_live_blocked_even_with_flags_but_wrong_token(settings):
    s = settings.model_copy(update={"dry_run": False, "live_trading": True,
                                    "live_confirm_token": "quase",
                                    "binance_api_key": "k", "binance_api_secret": "s"})
    assert live_gate_failures(s) == ["LIVE_CONFIRM_TOKEN não confere"]
    assert make_broker(s, lambda: "paper") == "paper"


def test_live_with_all_gates_still_does_not_send(settings):
    from engine.risk.kill_switch import KillSwitch
    s = settings.model_copy(update={"dry_run": False, "live_trading": True,
                                    "live_confirm_token": settings.LIVE_CONFIRM_PHRASE,
                                    "binance_api_key": "k", "binance_api_secret": "s"})
    ks = KillSwitch()
    ks.trip("x")
    assert live_gate_failures(s, ks) == ["kill switch acionado"]
    lb = LiveBroker(s)
    with pytest.raises(NotImplementedError):
        lb.submit()
