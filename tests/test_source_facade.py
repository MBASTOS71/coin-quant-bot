import asyncio
import json

import pytest

from engine.connectors.binance_ws import BinanceSource
from engine.execution.engine import PaperExecution
from engine.schemas import OrderStatus, Side, Trade

from .conftest import NOON_MS, make_book


def test_binance_source_queues_schema_events():
    src = BinanceSource(["BTC/USDT"])
    ev = src.ws.handle_message(json.dumps({"stream": "btcusdt@aggTrade", "data": {
        "a": 1, "p": "10", "q": "1", "T": 5, "m": False}}))
    src._push(ev)
    item = src._q.get_nowait()
    assert item.topic == "trade" and item.symbol == "BTC/USDT" and item.ts == 5


def test_binance_source_drops_books_not_trades_when_full():
    src = BinanceSource(["BTC/USDT"], max_queue=1)
    book = make_book().to_schema()
    src._push(book)
    src._push(book)  # cheio: livro descartado
    assert src.dropped == 1
    src._push(Trade(symbol="BTC/USDT", ts=1, price=1, qty=1, side=Side.BUY))
    assert src._q.get_nowait().topic == "trade"


def test_binance_source_stream_ends_on_close(monkeypatch):
    src = BinanceSource(["BTC/USDT"])

    async def fake_run():
        src._push(make_book().to_schema())
        await src.ws._stop.wait()

    monkeypatch.setattr(src.ws, "run", fake_run)

    async def go():
        out = []
        async for ev in src.stream():
            out.append(ev)
            await src.close()
        return out

    out = asyncio.run(asyncio.wait_for(go(), 2))
    assert [e.topic for e in out] == ["book"]


@pytest.fixture
def exe(settings):
    events = []
    x = PaperExecution.from_settings(settings, on_event=lambda t, m: events.append((t, m)),
                                     fetch_filters=False)
    x.events = events
    return x


def test_facade_buy_sell_cycle(exe):
    exe.on_market("book", make_book("ETH/USDT", mid=3000, qty=5, step=0.01).to_schema())
    o = exe.buy("ETH/USDT", edge_bps=60, reason="teste", now=NOON_MS + 5)
    assert o.status == OrderStatus.FILLED, o.reject_reason
    assert 10 <= o.filled_qty * o.avg_price <= 20
    exe.on_market("book", make_book("ETH/USDT", mid=3030, qty=5, step=0.01,
                                    ts=NOON_MS + 5000).to_schema())
    s = exe.sell("ETH/USDT", now=NOON_MS + 5010)
    assert s.status == OrderStatus.FILLED
    assert exe.portfolio.pos("ETH/USDT").qty == 0
    snap = exe.portfolio_snapshot(NOON_MS + 6000)
    assert snap.trades_count == 1 and snap.win_rate == 1.0
    topics = [t for t, _ in exe.events]
    assert {"trace", "order", "fill", "portfolio"} <= set(topics)


def test_facade_heartbeat_trips_kill_switch(exe):
    exe.heartbeat(NOON_MS)
    exe.portfolio.cash = 96.0
    exe.heartbeat(NOON_MS + 1000)
    st = exe.risk_state(NOON_MS + 1000)
    assert st.kill_switch and "perda diária" in st.kill_reason
    with pytest.raises(PermissionError):
        exe.resume("change-me")


def test_facade_edge_threshold(exe):
    exe.on_market("book", make_book("ETH/USDT", mid=3000, qty=5, step=0.01).to_schema())
    assert exe.edge_threshold_bps("ETH/USDT") == pytest.approx(40, abs=0.5)
    assert exe.edge_threshold_bps("SUI/USDT") is None
