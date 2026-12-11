import os

import pytest

from engine.config import Settings
from engine.connectors.exchange_info import DEFAULT_FILTERS
from engine.connectors.orderbook import OrderBook
from engine.execution.paper_broker import PaperBroker
from engine.execution.portfolio import Portfolio
from engine.risk.manager import RiskManager

# 2026-12-11 14:40 UTC (dentro da janela 13-17)
NOON_MS = 1_797_000_000_000


@pytest.fixture
def settings(monkeypatch):
    # isola dos .env / variáveis da máquina
    fields = {f.upper() for f in Settings.model_fields}
    for k in list(os.environ):
        if k.upper() in fields:
            monkeypatch.delenv(k, raising=False)
    return Settings(_env_file=None)


@pytest.fixture
def filters():
    return dict(DEFAULT_FILTERS)


def make_book(symbol="BTC/USDT", mid=100_000.0, spread=0.02, qty=0.5, levels=20,
              step=1.0, ts=NOON_MS):
    b = OrderBook(symbol)
    half = spread / 2
    bids = [(mid - half - i * step, qty) for i in range(levels)]
    asks = [(mid + half + i * step, qty) for i in range(levels)]
    b.apply_snapshot(bids, asks, 1, ts)
    return b


@pytest.fixture
def book():
    return make_book()


@pytest.fixture
def portfolio():
    return Portfolio(cash=100.0)


@pytest.fixture
def broker(portfolio, filters):
    return PaperBroker(portfolio, filters, taker_fee_bps=10, maker_fee_bps=10)


@pytest.fixture
def risk(settings, filters):
    return RiskManager(settings, filters)
