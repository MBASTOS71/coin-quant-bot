"""Salvar/restaurar a simulação PAPER (engine/persistence.py)."""
import pytest

from engine.persistence import load_state, save_state
from tests.test_pipeline import FakeBus, clean_settings, feed, make  # noqa: F401


async def test_roundtrip_keeps_accounting_and_keeps_trading(clean_settings, tmp_path):
    bus = FakeBus()
    p = make(clean_settings, bus)
    last = await feed(p, 900, 3.0)
    assert [m for m in bus.msgs if m[0] == "fill"], "pré-condição: houve trades"
    cash, qty = p.portfolio.cash, {s: x.qty for s, x in p.portfolio.positions.items()}
    trades = p.strategy.perf.summary()["trades"]
    path = tmp_path / "state.pkl"
    save_state(p, path)
    # salvar não pode quebrar o pipeline vivo
    assert p.bus is bus and p.broker.on_fill is not None

    bus2 = FakeBus()
    q = load_state(path, clean_settings, bus2)
    assert q is not None and q is not p
    assert q.portfolio.cash == pytest.approx(cash)
    assert {s: x.qty for s, x in q.portfolio.positions.items()} == pytest.approx(qty)
    assert q.strategy.perf.summary()["trades"] == trades
    # religado: continua publicando no bus novo e o broker ainda notifica fills
    await feed(q, 300, -3.0, start=last, ts0=p.now_ms + 1000)
    assert {m[0] for m in bus2.msgs} >= {"kalman", "portfolio", "trace"}
    assert q.strategy.portfolio.cash == pytest.approx(q.portfolio.cash, abs=1e-6)


def test_load_missing_or_other_config_returns_none(clean_settings, tmp_path):
    assert load_state(tmp_path / "nada.pkl", clean_settings) is None
    p = make(clean_settings)
    path = tmp_path / "s.pkl"
    save_state(p, path)
    other = clean_settings.model_copy(update={"symbols": ["BTC/USDT"]})
    assert load_state(path, other) is None


def test_load_refuses_live(clean_settings, tmp_path):
    p = make(clean_settings)
    path = tmp_path / "s.pkl"
    save_state(p, path)
    live = clean_settings.model_copy(update={"dry_run": False, "live_trading": True})
    with pytest.raises(RuntimeError):
        load_state(path, live)
