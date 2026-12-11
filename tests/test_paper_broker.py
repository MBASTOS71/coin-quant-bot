import pytest

from engine.execution.paper_broker import PaperBroker
from engine.execution.portfolio import Portfolio
from engine.execution.types import WorkingOrder
from engine.schemas import OrderStatus, OrderType, Side, Trade

from .conftest import NOON_MS, make_book


def test_market_buy_walks_book_and_charges_taker_fee(broker, portfolio):
    book = make_book("SOL/USDT", mid=100.0, spread=0.02, qty=0.05, step=0.01)
    o = WorkingOrder("SOL/USDT", Side.BUY, qty=0.12)
    fills = broker.submit(o, book, now=NOON_MS)
    assert [f.price for f in fills] == pytest.approx([100.01, 100.02, 100.03])
    assert sum(f.qty for f in fills) == pytest.approx(0.12)
    assert o.status == OrderStatus.FILLED
    notional = sum(f.notional_usd for f in fills)
    assert sum(f.fee_usd for f in fills) == pytest.approx(notional * 0.001)
    assert portfolio.cash == pytest.approx(100 - notional * 1.001)
    assert all(not f.is_maker and f.slippage_bps > 0 for f in fills)


def test_market_respects_protection_limit_and_cancels_rest(broker):
    book = make_book("SOL/USDT", mid=100.0, spread=0.02, qty=0.05, step=0.05)
    o = WorkingOrder("SOL/USDT", Side.BUY, qty=0.2)
    fills = broker.submit(o, book, limit_price=100.07, now=NOON_MS)
    assert [f.price for f in fills] == pytest.approx([100.01, 100.06])
    assert o.status == OrderStatus.CANCELED
    assert o.filled_qty == pytest.approx(0.1)


def test_buy_never_exceeds_cash(filters):
    pf = Portfolio(cash=10.0)
    br = PaperBroker(pf, filters)
    book = make_book("SOL/USDT", mid=100.0, qty=10, step=0.01)
    o = WorkingOrder("SOL/USDT", Side.BUY, qty=1.0)
    br.submit(o, book, now=NOON_MS)
    assert pf.cash >= 0
    assert o.filled_qty < 0.1


def test_sell_round_trip_realizes_pnl_net_of_fees(broker, portfolio):
    b1 = make_book("SOL/USDT", mid=100.0, qty=5, step=0.01)
    broker.submit(WorkingOrder("SOL/USDT", Side.BUY, qty=0.15), b1, now=NOON_MS)
    b2 = make_book("SOL/USDT", mid=102.0, qty=5, step=0.01)
    s = WorkingOrder("SOL/USDT", Side.SELL, qty=0.15)
    fills = broker.submit(s, b2, now=NOON_MS + 1000)
    expected = 0.15 * 101.99 * 0.999 - 0.15 * 100.01 * 1.001
    assert fills[0].realized_pnl_usd == pytest.approx(expected)
    assert portfolio.pos("SOL/USDT").qty == 0
    assert portfolio.equity == pytest.approx(100 + expected)


def test_sell_cannot_exceed_position(broker, portfolio):
    book = make_book("SOL/USDT", mid=100.0, qty=5, step=0.01)
    o = WorkingOrder("SOL/USDT", Side.SELL, qty=1.0)
    assert broker.submit(o, book, now=NOON_MS) == []
    assert portfolio.cash == 100


def test_resting_limit_fills_as_maker_on_trade_through(broker):
    book = make_book("SOL/USDT", mid=100.0, spread=0.02, qty=5, step=0.01)
    o = WorkingOrder("SOL/USDT", Side.BUY, qty=0.1, type=OrderType.LIMIT, price=99.95)
    assert broker.submit(o, book, now=NOON_MS) == []
    assert o.id in broker.open_orders
    # trade no mesmo preço, agressor vendedor, menor que a ordem -> parcial
    t = Trade(symbol="SOL/USDT", ts=NOON_MS + 1, price=99.95, qty=0.04, side=Side.SELL)
    f = broker.on_trade(t)
    assert f[0].qty == pytest.approx(0.04) and f[0].is_maker
    assert o.status == OrderStatus.PARTIALLY_FILLED
    # trade abaixo do preço -> executa o resto
    t2 = Trade(symbol="SOL/USDT", ts=NOON_MS + 2, price=99.90, qty=0.01, side=Side.SELL)
    broker.on_trade(t2)
    assert o.status == OrderStatus.FILLED and o.id not in broker.open_orders
    assert o.avg_price == pytest.approx(99.95)


def test_resting_limit_fills_when_book_crosses(broker):
    book = make_book("SOL/USDT", mid=100.0, qty=5, step=0.01)
    o = WorkingOrder("SOL/USDT", Side.BUY, qty=0.1, type=OrderType.LIMIT, price=99.95)
    broker.submit(o, book, now=NOON_MS)
    broker.on_book(make_book("SOL/USDT", mid=99.90, qty=5, step=0.01))
    assert o.status == OrderStatus.FILLED


def test_limit_maker_rejected_if_crossing(broker):
    book = make_book("SOL/USDT", mid=100.0, qty=5, step=0.01)
    o = WorkingOrder("SOL/USDT", Side.BUY, qty=0.1, type=OrderType.LIMIT_MAKER, price=100.5)
    assert broker.submit(o, book, now=NOON_MS) == []
    assert o.status == OrderStatus.REJECTED


def test_cancel_all(broker):
    book = make_book("SOL/USDT", mid=100.0, qty=5, step=0.01)
    for p in (99.0, 98.0):
        broker.submit(WorkingOrder("SOL/USDT", Side.BUY, qty=0.1,
                                   type=OrderType.LIMIT, price=p), book, now=NOON_MS)
    assert len(broker.cancel_all()) == 2 and not broker.open_orders


def test_fill_schema_fields(broker):
    book = make_book("SOL/USDT", mid=100.0, qty=5, step=0.01)
    o = WorkingOrder("SOL/USDT", Side.BUY, qty=0.1, ts=NOON_MS - 50)
    f = broker.submit(o, book, now=NOON_MS)[0]
    d = f.model_dump(mode="json")
    assert d["kind"] == "BUY" and d["mode"] == "PAPER" and d["latency_ms"] == 50
    assert o.to_schema().notional_usd == pytest.approx(0.1 * o.avg_price)
