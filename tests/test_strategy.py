import math

import pytest

from engine.backtest.run import run
from engine.backtest.synthetic import SynthConfig, generate
from engine.models.edge import EdgeConfig
from engine.models.kalman import KalmanConfig
from engine.models.types import Side
from engine.schemas import Action, DecisionTraceEntry, Portfolio, Signal
from engine.strategy.continuous import ContinuousStrategy, StrategyConfig
from engine.trace.decision_trace import DecisionTrace

from tests.quant_helpers import make_book

T0 = 1_765_411_200_000  # ms


def trending_books(n, symbol="SOL/USDT", bps_per_s=3.0, start=100.0, ts0=T0):
    for i in range(n):
        mid = start * math.exp(bps_per_s * 1e-4 * i)
        yield make_book(symbol, ts0 + i * 1000, bid=mid - 0.005, ask=mid + 0.005, bid_qty=50, ask_qty=50)


def cfg_one(symbol="SOL/USDT", **kw):
    base = dict(symbols=(symbol,), warmup_updates=50, cooldown_s=0, min_eval_interval_s=0,
                kalman=KalmanConfig(horizon_s=120))
    base.update(kw)
    return StrategyConfig(**base)


def test_no_entry_before_warmup_and_no_entry_without_edge():
    s = ContinuousStrategy(cfg_one(warmup_updates=10_000))
    assert all(s.on_book(b) is None for b in trending_books(300))
    flat = ContinuousStrategy(cfg_one())
    assert all(flat.on_book(b) is None for b in trending_books(500, bps_per_s=0.0))
    assert flat.trace.counts["BUY"] == 0


def test_entry_on_trend_respects_position_cap_and_min_notional():
    s = ContinuousStrategy(cfg_one())
    intent = None
    for b in trending_books(600):
        intent = s.on_book(b)
        if intent:
            break
    assert intent is not None and intent.side is Side.BUY
    assert intent.notional_usd <= 0.20 * 100 + 1e-9
    assert intent.notional_usd >= 10
    sig = s.signal("SOL/USDT")
    assert isinstance(sig, Signal) and sig.action is Action.BUY and sig.edge_buy_bps >= sig.threshold_bps


def test_blocked_when_20pct_is_below_min_notional():
    s = ContinuousStrategy(cfg_one(initial_capital=40.0))  # 20% = 8 USDT < 10
    assert all(s.on_book(b) is None for b in trending_books(600))
    blocked = [e for e in s.trace.tail(1000) if e.action is Action.BLOCKED]
    assert blocked and any(not c.passed and c.rule == "min_notional" for c in blocked[-1].checks)


def test_compounding_scales_size_with_equity():
    s = ContinuousStrategy(cfg_one())
    s.portfolio.cash = 200.0  # lucro realizado
    intent = next(i for i in (s.on_book(b) for b in trending_books(600)) if i)
    assert intent.notional_usd == pytest.approx(40.0, rel=1e-6)
    s2 = ContinuousStrategy(cfg_one(compounding=False))
    s2.portfolio.cash = 200.0
    intent2 = next(i for i in (s2.on_book(b) for b in trending_books(600)) if i)
    assert intent2.notional_usd == pytest.approx(20.0, rel=1e-6)


def test_take_profit_exit_and_trade_metrics():
    s = ContinuousStrategy(cfg_one(take_profit_bps=30))
    books = list(trending_books(900))
    exits = 0
    for b in books:
        it = s.on_book(b)
        if it:
            s.on_fill(it.symbol, it.side, it.qty, it.limit_price, b.ts)
            exits += it.side is Side.SELL
    assert exits >= 1
    perf = s.perf.summary()
    assert perf["trades"] >= 1 and perf["win_rate_pct"] == 100.0
    pf = s.portfolio_schema()
    assert isinstance(pf, Portfolio) and pf.equity_usd > 100


def test_daily_kill_switch_flattens_and_blocks():
    s = ContinuousStrategy(cfg_one(stop_loss_bps=1e9, max_hold_s=1e9))
    pending = None
    for b in trending_books(600):
        it = s.on_book(b)
        if it:
            s.on_fill(it.symbol, it.side, it.qty, it.limit_price, b.ts)
            pending = it
            break
    assert pending is not None
    ts = pending.ts
    # crash de 20% no SOL -> posição de 20 USDT perde ~4 USDT = 4% > 3%
    last_mid = s.marks["SOL/USDT"]
    out = None
    for k in range(1, 5):
        mid = last_mid * 0.8
        out = s.on_book(make_book("SOL/USDT", ts + k * 1000, bid=mid - 0.005, ask=mid + 0.005, bid_qty=50, ask_qty=50)) or out
    assert s.killed
    assert out is not None and out.side is Side.SELL and out.flatten
    s.on_fill(out.symbol, out.side, out.qty, out.limit_price, out.ts)
    # continua bloqueado no mesmo dia mesmo com tendência forte
    assert all(s.on_book(b) is None for b in trending_books(300, start=mid, ts0=ts + 10_000))
    assert any(e.action is Action.FLATTEN for e in s.trace.tail(5000))


def test_external_kill_blocks_entries():
    s = ContinuousStrategy(cfg_one())
    s.set_external_kill(True)
    assert all(s.on_book(b) is None for b in trending_books(600))


def test_trace_entries_follow_contract_and_hold_is_sampled():
    tr = DecisionTrace(hold_sample_ms=10_000)
    s = ContinuousStrategy(cfg_one(), tr)
    for b in trending_books(100, bps_per_s=0.0):
        s.on_book(b)
    entries = tr.tail(1000)
    assert all(isinstance(e, DecisionTraceEntry) for e in entries)
    assert 5 <= len(entries) <= 15  # 100 s de HOLD amostrados a cada 10 s
    assert tr.counts["HOLD"] >= 90
    assert "SOL/USDT" in entries[-1].message


def test_backtest_smoke_synthetic_respects_limits():
    cfg = StrategyConfig()
    strat = run(generate(cfg.symbols, SynthConfig(seconds=1800, seed=11)), cfg)
    pf = strat.portfolio_schema()
    assert pf.cash_usd >= -1e-9
    for p in pf.positions:
        assert p.qty >= 0
        assert p.exposure_pct <= cfg.max_position_pct * 1.05
    a = strat.analytics()
    assert a["hedge"]["action"] == "DISABLED"


def test_pending_intent_times_out():
    s = ContinuousStrategy(cfg_one(pending_timeout_s=5))
    books = list(trending_books(700))
    first = None
    n_intents = 0
    for b in books:
        it = s.on_book(b)
        if it:
            n_intents += 1
            first = first or it
    assert first is not None and n_intents >= 2  # sem fill, re-emite após o timeout
    assert any("sem resposta do broker" in e.message for e in s.trace.tail(5000))
