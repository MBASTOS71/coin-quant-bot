"""Ações EUA (Alpaca) e câmbio (OANDA): parsers, filtros, horário e travas."""
import datetime as dt

import pytest

from engine.config import Settings
from engine.connectors.alpaca_ws import parse_message, parse_ts
from engine.connectors.oanda_stream import OandaSource, parse_price
from engine.markets import (load_market_filters, market_of, oanda_instrument,
                            us_regular_session)


def _ms(y, m, d, h, mi):
    return int(dt.datetime(y, m, d, h, mi, tzinfo=dt.timezone.utc).timestamp() * 1000)


def test_alpaca_quote_and_trade():
    by = {"AAPL": "AAPL/USD"}
    last: dict = {}
    evs = parse_message({"T": "q", "S": "AAPL", "bp": 199.9, "bs": 2, "ap": 200.1, "as": 3,
                         "t": "2026-12-10T15:00:00.123456789Z"}, by, last)
    book = evs[0].data
    assert evs[0].topic == "book" and evs[1].topic == "tick"
    assert book.symbol == "AAPL/USD" and book.bids[0].qty == 200 and book.asks[0].qty == 300
    assert book.ts == _ms(2026, 12, 10, 15, 0) + 123
    tr = parse_message({"T": "t", "S": "AAPL", "p": 200.0, "s": 5, "i": 1,
                        "t": "2026-12-10T15:00:01Z"}, by, last)[0].data
    assert tr.price == 200.0 and tr.qty == 5
    # livro cruzado, lado vazio ou ativo fora da lista: ignorados
    assert parse_message({"T": "q", "S": "AAPL", "bp": 201, "bs": 1, "ap": 200, "as": 1,
                          "t": "2026-12-10T15:00:00Z"}, by, last) == []
    assert parse_message({"T": "q", "S": "AAPL", "bp": 0, "bs": 0, "ap": 200, "as": 1,
                          "t": "2026-12-10T15:00:00Z"}, by, last) == []
    assert parse_message({"T": "q", "S": "MSFT", "bp": 1, "ap": 2, "t": "x"}, by, last) == []
    assert parse_ts("2026-12-10T15:00:00Z") == _ms(2026, 12, 10, 15, 0)


def test_us_regular_session_dst():
    # inverno (EST, UTC-5): 9h30 NY = 14h30 UTC
    assert not us_regular_session(_ms(2026, 12, 10, 14, 29))
    assert us_regular_session(_ms(2026, 12, 10, 14, 30))
    assert not us_regular_session(_ms(2026, 12, 10, 21, 0))
    # verão (EDT, UTC-4): 9h30 NY = 13h30 UTC
    assert us_regular_session(_ms(2026, 7, 15, 13, 30))
    assert not us_regular_session(_ms(2026, 7, 15, 20, 0))
    assert not us_regular_session(_ms(2026, 12, 12, 16, 0))  # sábado


def test_oanda_direct_and_inverted():
    by = {oanda_instrument(s)[0]: (s, oanda_instrument(s)[1]) for s in ("EUR/USD", "JPY/USD")}
    assert oanda_instrument("JPY/USD") == ("USD_JPY", True)
    assert oanda_instrument("EUR/USD") == ("EUR_USD", False)
    msg = {"type": "PRICE", "instrument": "EUR_USD", "time": "1765480000.500000000", "tradeable": True,
           "bids": [{"price": "1.16000", "liquidity": 1000000}, {"price": "1.15990", "liquidity": 5000000}],
           "asks": [{"price": "1.16010", "liquidity": 1000000}]}
    b = parse_price(msg, by)[0].data
    assert b.ts == 1765480000500 and b.best_bid == 1.16 and len(b.bids) == 2
    inv = parse_price({"type": "PRICE", "instrument": "USD_JPY", "time": "1765480000", "tradeable": True,
                       "bids": [{"price": "160.00", "liquidity": 1000000}],
                       "asks": [{"price": "160.02", "liquidity": 1000000}]}, by)[0].data
    assert inv.symbol == "JPY/USD"
    assert inv.best_bid == pytest.approx(1 / 160.02) and inv.best_ask == pytest.approx(1 / 160.0)
    assert inv.bids[0].qty == pytest.approx(160.02e6)  # unidades de JPY
    assert parse_price({**msg, "tradeable": False}, by) == []  # fim de semana
    assert parse_price({"type": "HEARTBEAT"}, by) == []


def test_oanda_only_practice():
    with pytest.raises(SystemExit):
        OandaSource(["EUR/USD"], "t", "a", env="live")


def test_filters_and_live_guard():
    s = Settings(_env_file=None, exchange="alpaca", symbols="AAPL/USD,SPY/USD", min_notional_usd=1)
    f = load_market_filters(s)
    assert f["AAPL/USD"].min_notional == 1.0 and f["AAPL/USD"].round_qty(0.1234567) == 0.123456
    fx = load_market_filters(Settings(_env_file=None, exchange="oanda", symbols="EUR/USD"))
    assert fx["EUR/USD"].round_qty(12.7) == 12.0
    assert market_of("binance") == "binance"
    for ex in ("alpaca", "oanda"):
        with pytest.raises(ValueError):
            Settings(_env_file=None, exchange=ex, dry_run=False, live_trading=True,
                     live_confirm_token="I_UNDERSTAND_REAL_MONEY_RISK")
    pub = Settings(_env_file=None, alpaca_api_key="k", oanda_api_token="t").public_dict()
    assert "alpaca_api_key" not in pub and "oanda_api_token" not in pub


def test_pipeline_runs_with_stock_book():
    from engine.pipeline import QuantPipeline
    from engine.schemas import OrderBookL2, PriceLevel

    s = Settings(_env_file=None, exchange="alpaca", symbols="AAPL/USD")
    p = QuantPipeline(s)  # sem rede: filtros locais
    assert "AAPL/USD" in p.filters
    import asyncio
    from engine.sim.source import MarketEvent
    ob = OrderBookL2(symbol="AAPL/USD", ts=_ms(2026, 12, 10, 16, 0),
                     bids=[PriceLevel(price=199.9, qty=200)], asks=[PriceLevel(price=200.1, qty=200)])
    asyncio.run(p.on_event(MarketEvent("book", ob)))
    assert p.books["AAPL/USD"].mid == pytest.approx(200.0)


def test_kraken_fx_book_trade_and_inversion():
    from engine.connectors.kraken_fx import KrakenFxSource, kraken_pair

    assert kraken_pair("CAD/USD") == ("USD/CAD", True) and kraken_pair("EUR/USD") == ("EUR/USD", False)
    assert market_of("kraken_fx") == "kraken_fx" and market_of("cambio") == "kraken_fx"
    src = KrakenFxSource(["EUR/USD", "CAD/USD"])
    ts = "2026-12-11T21:00:00.000000Z"
    evs = src.handle({"channel": "book", "type": "snapshot", "data": [
        {"symbol": "USD/CAD", "bids": [{"price": 1.4, "qty": 100}], "asks": [{"price": 1.5, "qty": 200}],
         "timestamp": ts}]})
    b = evs[0].data
    assert b.symbol == "CAD/USD"
    assert b.best_bid == pytest.approx(1 / 1.5) and b.best_ask == pytest.approx(1 / 1.4)
    assert b.bids[0].qty == pytest.approx(300)  # 200 USD * 1.5 = 300 CAD
    src.handle({"channel": "book", "type": "snapshot", "data": [
        {"symbol": "EUR/USD", "bids": [{"price": 1.07, "qty": 5}], "asks": [{"price": 1.08, "qty": 5}],
         "timestamp": ts}]})
    up = src.handle({"channel": "book", "type": "update", "data": [
        {"symbol": "EUR/USD", "bids": [{"price": 1.075, "qty": 2}], "asks": [{"price": 1.08, "qty": 0},
                                                                          {"price": 1.079, "qty": 1}],
         "timestamp": ts}]})[0].data
    assert up.best_bid == 1.075 and up.best_ask == 1.079
    tr = src.handle({"channel": "trade", "type": "update", "data": [
        {"symbol": "USD/CAD", "side": "buy", "price": 1.4, "qty": 10, "trade_id": 1, "timestamp": ts}]})[0].data
    assert tr.symbol == "CAD/USD" and tr.price == pytest.approx(1 / 1.4) and tr.side.value == "SELL"
    assert src.handle({"channel": "heartbeat"}) == []


def test_gold_alias_and_fraction():
    from engine.connectors.kraken_fx import kraken_pair
    from engine.markets import fx_filters

    assert kraken_pair("XAU/USD") == ("PAXG/USD", False)
    assert fx_filters(["XAU/USD"])["XAU/USD"].round_qty(0.005432) == 0.0054
