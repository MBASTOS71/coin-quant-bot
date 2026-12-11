import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.schemas import OrderBookL2, PriceLevel  # noqa: E402


def make_book(symbol="BTC/USDT", ts=0, bid=100.0, ask=100.01, bid_qty=1.0, ask_qty=1.0, levels=5, step=0.01, depth_qty=None):
    dq = depth_qty if depth_qty is not None else max(bid_qty, ask_qty)
    bids = [PriceLevel(price=bid - k * step, qty=bid_qty if k == 0 else dq) for k in range(levels)]
    asks = [PriceLevel(price=ask + k * step, qty=ask_qty if k == 0 else dq) for k in range(levels)]
    return OrderBookL2(symbol=symbol, ts=int(ts), bids=bids, asks=asks)
