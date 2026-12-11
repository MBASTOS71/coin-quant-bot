import json

import pytest

from engine.connectors.binance_ws import (BinanceSpotWS, backoff_delay,
                                          build_stream_url, to_stream_symbol)
from engine.connectors.exchange_info import SymbolFilters, parse_exchange_info
from engine.connectors.orderbook import OrderBook
from engine.schemas import OrderBookL2, Side, Tick, Trade

SYMS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "SUI/USDT"]


def test_stream_url_has_all_streams():
    url = build_stream_url(SYMS, "wss://x")
    assert url.startswith("wss://x/stream?streams=")
    for s in SYMS:
        ss = to_stream_symbol(s)
        for k in ("@depth20@100ms", "@aggTrade", "@bookTicker"):
            assert ss + k in url


def test_parse_depth_returns_schema_and_updates_book():
    ws = BinanceSpotWS(SYMS)
    msg = {"stream": "btcusdt@depth20@100ms", "data": {
        "lastUpdateId": 42,
        "bids": [["100.0", "1.0"], ["99.0", "2.0"]],
        "asks": [["101.0", "3.0"], ["102.0", "1.0"]]}}
    ev = ws.handle_message(json.dumps(msg), recv_ms=123)
    assert isinstance(ev, OrderBookL2)
    assert ev.best_bid == 100.0 and ev.best_ask == 101.0 and ev.ts == 123
    assert ws.books["BTC/USDT"].mid == 100.5
    assert ws.books["BTC/USDT"].last_update_id == 42


def test_parse_aggtrade_aggressor_side():
    ws = BinanceSpotWS(SYMS)
    sell = {"stream": "solusdt@aggTrade", "data": {
        "a": 7, "p": "150.5", "q": "2", "T": 1000, "m": True}}
    buy = {"stream": "solusdt@aggTrade", "data": {
        "a": 8, "p": "150.6", "q": "1", "T": 1001, "m": False}}
    t1, t2 = ws.handle_message(json.dumps(sell)), ws.handle_message(json.dumps(buy))
    assert isinstance(t1, Trade) and t1.side == Side.SELL and t1.symbol == "SOL/USDT"
    assert t2.side == Side.BUY and t2.ts == 1001 and t2.trade_id == 8


def test_parse_bookticker_tick_with_microprice():
    ws = BinanceSpotWS(SYMS)
    ws.last_price["SUI/USDT"] = 3.0
    msg = {"stream": "suiusdt@bookTicker", "data": {
        "u": 1, "b": "2.0", "B": "3", "a": "4.0", "A": "1"}}
    t = ws.handle_message(json.dumps(msg), recv_ms=5)
    assert isinstance(t, Tick)
    assert t.mid == 3.0
    # microprice puxa para o ask quando há mais volume no bid
    assert t.microprice == pytest.approx((2 * 1 + 4 * 3) / 4)
    assert t.last == 3.0


def test_unknown_stream_ignored():
    ws = BinanceSpotWS(["BTC/USDT"])
    assert ws.handle_message(json.dumps({"stream": "dogeusdt@trade", "data": {}})) is None
    assert ws.handle_message(json.dumps({"result": None, "id": 1})) is None


def test_backoff_bounded():
    for attempt in range(12):
        d = backoff_delay(attempt, base=0.5, cap=30)
        assert 0 < d <= 30


def test_orderbook_metrics_and_diff():
    b = OrderBook("X")
    b.apply_snapshot([(99, 1), (98, 1)], [(101, 1), (102, 3)])
    assert b.mid == 100 and b.spread_bps == pytest.approx(200)
    assert b.imbalance(2) == pytest.approx((2 - 4) / 6)
    b.apply_diff([(99, 0), (100, 2)], [(101, 0)], 2)
    assert b.best_bid == 100 and b.best_ask == 102
    assert OrderBook.from_schema(b.to_schema()).bids == b.bids


def test_symbol_filters_rounding():
    f = SymbolFilters("BTC/USDT", 0.01, 0.00001, 0.00001, 5.0)
    assert f.round_qty(0.000199999) == 0.00019
    assert f.round_price(100.019) == 100.01
    assert f.round_price(100.011, side_up=True) == 100.02


def test_parse_exchange_info():
    payload = {"symbols": [{"symbol": "SUIUSDT", "filters": [
        {"filterType": "PRICE_FILTER", "tickSize": "0.00010000"},
        {"filterType": "LOT_SIZE", "stepSize": "0.10000000", "minQty": "0.10000000"},
        {"filterType": "NOTIONAL", "minNotional": "5.00000000"}]}]}
    out = parse_exchange_info(payload, ["SUI/USDT"])
    assert out["SUI/USDT"].step_size == 0.1 and out["SUI/USDT"].min_notional == 5.0
