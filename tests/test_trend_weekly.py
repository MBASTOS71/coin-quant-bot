"""Tendência semanal (engine/trend/weekly.py) sem rede: dados simulados."""
import datetime as dt

import pytest

import engine.trend.weekly as w

SUN = int(dt.datetime(2026, 12, 6, tzinfo=dt.timezone.utc).timestamp() * 1000)  # domingo
DAY = w.DAY_MS


def fake(monkeypatch, closes_by_sym, price_by_sym):
    def daily(sym, n=0):
        cl = closes_by_sym[sym]
        start = SUN - (len(cl) - 1) * DAY
        return [(start + i * DAY, c) for i, c in enumerate(cl)]
    monkeypatch.setattr(w, "daily_closes", daily)
    monkeypatch.setattr(w, "last_price", lambda s: price_by_sym[s])


def test_buys_above_sma_and_stays_out_below(monkeypatch, tmp_path):
    up = [100.0] * 199 + [150.0]      # fechamento > média 200d
    down = [100.0] * 199 + [50.0]     # fechamento < média
    fake(monkeypatch, {"BTC/USDT": up, "ETH/USDT": down}, {"BTC/USDT": 150.0, "ETH/USDT": 50.0})
    bot = w.WeeklyTrend(["BTC/USDT", "ETH/USDT"], tmp_path / "s.json")
    bot.step(now_ms=SUN + DAY + 1000)
    assert bot.s.qty["BTC/USDT"] == pytest.approx(50 * 0.999 / 150)
    assert bot.s.qty["ETH/USDT"] == 0
    assert bot.s.trades == 1 and bot.s.cash == pytest.approx(50)
    assert bot.s.equity() == pytest.approx(100 - 0.05)
    # religar: retoma o mesmo estado e não decide de novo no mesmo domingo
    again = w.WeeklyTrend(["BTC/USDT", "ETH/USDT"], tmp_path / "s.json")
    again.step(now_ms=SUN + DAY + 5000)
    assert again.s.trades == 1


def test_sells_when_trend_breaks_next_sunday(monkeypatch, tmp_path):
    up = [100.0] * 199 + [150.0]
    fake(monkeypatch, {"BTC/USDT": up}, {"BTC/USDT": 150.0})
    bot = w.WeeklyTrend(["BTC/USDT"], tmp_path / "s.json")
    bot.step(now_ms=SUN + DAY)
    assert bot.s.qty["BTC/USDT"] > 0
    nxt = up + [100.0] * 6 + [60.0]   # domingo seguinte, abaixo da média
    fake(monkeypatch, {"BTC/USDT": [*nxt]}, {"BTC/USDT": 60.0})
    monkeypatch.setattr(w, "daily_closes", lambda sym, n=0: [(SUN - 199 * DAY + i * DAY, c) for i, c in enumerate(nxt)])
    bot.step(now_ms=SUN + 8 * DAY)
    assert bot.s.qty["BTC/USDT"] == 0 and bot.s.trades == 2
