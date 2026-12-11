"""Integração motor -> risco -> paper broker. Depende de engine/execution e
engine/risk (frente de conectores); é pulado se esses módulos não existirem."""
import math
import os

import pytest

pytest.importorskip("engine.execution.order_queue")
pytest.importorskip("engine.risk.manager")

from engine.config import Settings  # noqa: E402
from engine.connectors.exchange_info import DEFAULT_FILTERS  # noqa: E402
from engine.pipeline import QuantPipeline  # noqa: E402
from engine.schemas import OrderBookL2, PriceLevel  # noqa: E402

T0 = 1_797_000_000_000  # 2026-12-11 14:40 UTC


class FakeBus:
    def __init__(self):
        self.msgs = []
        self.kill = False

    async def publish(self, topic, data, symbol=None):
        self.msgs.append((topic, data, symbol))

    async def kill_active(self):
        return self.kill


class Ev:
    def __init__(self, topic, data):
        self.topic, self.data = topic, data

    @property
    def symbol(self):
        return self.data.symbol


@pytest.fixture
def clean_settings(monkeypatch):
    fields = {f.upper() for f in Settings.model_fields}
    for k in list(os.environ):
        if k.upper() in fields:
            monkeypatch.delenv(k, raising=False)
    return Settings(_env_file=None, symbols=["SOL/USDT"])


def book(ts, mid, sym="SOL/USDT", qty=500.0):
    bids = [PriceLevel(price=round(mid - 0.005 - k * 0.01, 4), qty=qty) for k in range(10)]
    asks = [PriceLevel(price=round(mid + 0.005 + k * 0.01, 4), qty=qty) for k in range(10)]
    return OrderBookL2(symbol=sym, ts=ts, bids=bids, asks=asks)


async def feed(p, n, bps_per_s, start=100.0, ts0=T0):
    mid = start
    for i in range(n):
        mid = start * math.exp(bps_per_s * 1e-4 * i)
        await p.on_event(Ev("book", book(ts0 + i * 1000, mid)))
    return mid


def make(settings, bus=None):
    p = QuantPipeline(settings, bus, filters=dict(DEFAULT_FILTERS))
    s = p.strategy.cfg
    s.warmup_updates, s.cooldown_s, s.min_eval_interval_s = 50, 0, 0
    return p


async def test_pipeline_trades_via_risk_and_broker_and_publishes(clean_settings):
    bus = FakeBus()
    p = make(clean_settings, bus)
    await feed(p, 900, 3.0)
    topics = {m[0] for m in bus.msgs}
    assert {"kalman", "signal", "portfolio", "risk", "trace", "analytics", "order", "fill"} <= topics
    fills = [m[1] for m in bus.msgs if m[0] == "fill"]
    assert fills and fills[0].side.value == "BUY"
    assert fills[0].notional_usd <= 0.20 * 100 + 1e-6
    # carteira do motor espelha a do broker
    assert p.strategy.portfolio.cash == pytest.approx(p.portfolio.cash, abs=1e-6)
    snap = p.portfolio_snapshot()
    assert snap.equity_usd > 0 and 0 <= snap.matched_inventory_pct <= 1


async def test_pipeline_flat_market_never_orders(clean_settings):
    bus = FakeBus()
    p = make(clean_settings, bus)
    await feed(p, 400, 0.0)
    assert not [m for m in bus.msgs if m[0] in ("order", "fill")]


async def test_pipeline_respects_redis_kill(clean_settings):
    bus = FakeBus()
    bus.kill = True
    p = make(clean_settings, bus)
    await feed(p, 900, 3.0)
    assert not [m for m in bus.msgs if m[0] == "fill"]
    assert p.risk.kill_switch.tripped and p.strategy.external_kill


def test_pipeline_refuses_live(monkeypatch, clean_settings):
    s = clean_settings.model_copy(update={"dry_run": False, "live_trading": True})
    with pytest.raises(RuntimeError):
        QuantPipeline(s, None, filters=dict(DEFAULT_FILTERS))
