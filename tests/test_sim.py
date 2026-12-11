import csv
import gzip
import json

from engine.bus import envelope
from engine.main import Throttle
from engine.schemas import OrderBookL2, PriceLevel, Side
from engine.sim.history import norm_ts, parse_vision_aggtrades
from engine.sim.live import parse_message
from engine.sim.replay import ReplaySource
from engine.sim.synthetic import SyntheticSource


def test_microprice_leans_to_thin_side():
    b = OrderBookL2(symbol="X/USDT", ts=0, bids=[PriceLevel(price=99, qty=9)],
                    asks=[PriceLevel(price=101, qty=1)])
    assert b.mid == 100 and b.microprice > 100  # muita compra -> puxa p/ ask


def test_norm_ts_micro_and_milli():
    assert norm_ts(1733900000000) == 1733900000000
    assert norm_ts(1733900000000123) == 1733900000000


def test_parse_vision_aggtrades():
    rows = list(parse_vision_aggtrades("1,100.5,0.1,1,1,1733900000000123,True,True\n"))
    assert rows == [[1733900000000, "100.5", "0.1", True]]


def _write_agg(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ts_ms", "price", "qty", "is_buyer_maker"])
        w.writerows(rows)


async def test_replay_merges_symbols_in_time_order(tmp_path):
    _write_agg(tmp_path / "BTCUSDT" / "aggTrades-2026-12-10.csv.gz",
               [[1000, 100, 1, "False"], [3000, 101, 1, "True"]])
    _write_agg(tmp_path / "SOLUSDT" / "aggTrades-2026-12-10.csv.gz",
               [[2000, 10, 1, "False"]])
    src = ReplaySource(["BTC/USDT", "SOL/USDT"], tmp_path, speed=0)
    evs = [e async for e in src.stream()]
    trades = [e.data for e in evs if e.topic == "trade"]
    assert [t.ts for t in trades] == [1000, 2000, 3000]
    assert trades[2].side == Side.SELL  # buyer maker -> agressor vendedor
    books = [e.data for e in evs if e.topic == "book"]
    assert books and all(b.best_bid < b.best_ask for b in books)


async def test_replay_from_klines(tmp_path):
    p = tmp_path / "SUIUSDT" / "klines-1m-2026-12-10.csv.gz"
    p.parent.mkdir(parents=True)
    with gzip.open(p, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ts_ms", "open", "high", "low", "close", "volume"])
        w.writerow([0, 4.0, 4.2, 3.9, 4.1, 1000])
    evs = [e async for e in ReplaySource(["SUI/USDT"], tmp_path, speed=0).stream()]
    prices = [e.data.price for e in evs if e.topic == "trade"]
    assert prices == [4.0, 3.9, 4.2, 4.1]


async def test_synthetic_emits_all_topics():
    src = SyntheticSource(["BTC/USDT", "SUI/USDT"], speed=0, max_events=20)
    topics = {e.topic for e in [e async for e in src.stream()]}
    assert topics == {"trade", "book", "tick"}


def test_live_parse_depth_and_trade():
    by_id = {"BTCUSDT": "BTC/USDT"}
    depth = {"stream": "btcusdt@depth20@100ms", "data": {
        "lastUpdateId": 1, "bids": [["100", "2"]], "asks": [["101", "1"]]}}
    evs = parse_message(depth, by_id)
    assert [e.topic for e in evs] == ["book", "tick"]
    trade = {"stream": "btcusdt@aggTrade", "data": {
        "a": 5, "p": "100.5", "q": "0.3", "T": 1733900000000, "m": False}}
    (ev,) = parse_message(trade, by_id)
    assert ev.data.side == Side.BUY and ev.data.price == 100.5


def test_throttle():
    t = Throttle({"tick": 10})
    assert t.allow("tick", "A", 0.0) and not t.allow("tick", "A", 0.05)
    assert t.allow("tick", "A", 0.11) and t.allow("tick", "B", 0.11)
    assert t.allow("fill", "A", 0.0) and t.allow("fill", "A", 0.0)


def test_envelope_shape():
    b = OrderBookL2(symbol="X/USDT", ts=5, bids=[PriceLevel(price=1, qty=1)],
                    asks=[PriceLevel(price=2, qty=1)])
    m = json.loads(envelope("book", b))
    assert m["topic"] == "book" and m["symbol"] == "X/USDT" and m["ts"] == 5
    assert m["data"]["asks"][0]["price"] == 2
