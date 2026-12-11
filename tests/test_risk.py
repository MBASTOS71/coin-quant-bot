import pytest

from engine.config import Settings
from engine.execution.portfolio import Portfolio
from engine.execution.types import WorkingOrder
from engine.risk.edge_gate import check_edge, round_trip_cost_bps
from engine.risk.kill_switch import DailyLossTracker, KillSwitch
from engine.risk.manager import RiskManager
from engine.risk.session_filter import SessionFilter
from engine.risk.sizing import position_cap, size_buy
from engine.risk.slippage_guard import estimate_sweep, protection_limit
from engine.schemas import Fill, OrderType, Side

from .conftest import NOON_MS, make_book

DAY = 86_400_000


def buy(edge=50.0, qty=0.0, sym="BTC/USDT", **kw):
    return WorkingOrder(sym, Side.BUY, qty=qty, expected_edge_bps=edge, **kw)


def rules(dec):
    return {c.rule: c.passed for c in dec.checks}


# ---------------------------------------------------------------- edge gate
def test_edge_gate_requires_2x_round_trip_cost():
    cost = round_trip_cost_bps(10, 10, 2, 2)
    assert cost == 24
    assert check_edge(48.0, cost, multiple=2).passed
    e = check_edge(47.9, cost, multiple=2)
    assert not e.passed and e.required_bps == 48


def test_risk_rejects_low_edge(risk, book, portfolio):
    d = risk.check(buy(edge=39), book, portfolio, now=NOON_MS)
    assert not d.approved and rules(d)["edge>=2x_cost"] is False
    # 2 x (10 bps entrada + 10 bps saída + slippage ~0)
    assert d.cost_bps == pytest.approx(20, abs=0.1)
    assert d.threshold_bps == pytest.approx(40, abs=0.1)


def test_risk_approves_and_sizes_20pct(risk, book, portfolio):
    d = risk.check(buy(edge=50), book, portfolio, now=NOON_MS)
    assert d.approved, d.reason
    assert d.qty * book.best_ask <= 20.0 + 1e-9
    assert d.qty * book.best_ask >= 10.0
    assert d.limit_price == pytest.approx(book.mid * 1.001)


# ------------------------------------------------------------------ sizing
def test_compounding_scales_with_equity(settings, filters):
    pf = Portfolio(cash=200.0, initial_capital=100.0)
    assert position_cap(pf, settings) == pytest.approx(40.0)
    fixed = settings.model_copy(update={"compounding": False})
    assert position_cap(pf, fixed) == pytest.approx(20.0)


def test_sizing_respects_existing_exposure_and_min_notional(settings, filters):
    pf = Portfolio(cash=100.0)
    pf.positions["SOL/USDT"] = pf.pos("SOL/USDT")
    pf.pos("SOL/USDT").qty = 0.12
    pf.pos("SOL/USDT").avg_cost = 100.0
    pf.mark("SOL/USDT", 100.0)
    pf.cash = 88.0  # equity 100 -> teto 20, exposto 12 -> espaço 8 < 10
    r = size_buy(100.0, "SOL/USDT", pf, settings, filters["SOL/USDT"], 0.001)
    assert not r.ok and "limite de posição" in r.reason


def test_min_notional_rejects_tiny_capital(settings, filters, book):
    pf = Portfolio(cash=40.0)  # 20% = 8 USDT < 10
    rm = RiskManager(settings, filters)
    d = rm.check(buy(), book, pf, now=NOON_MS)
    assert not d.approved and rules(d).get("max_position_pct") is False


# ---------------------------------------------------------------- slippage
def test_slippage_guard_blocks_thin_book(risk, portfolio):
    thin = make_book("BTC/USDT", mid=100_000, spread=0.02, qty=0.00005, step=200)
    d = risk.check(buy(edge=500), thin, portfolio, now=NOON_MS)
    assert not d.approved and rules(d)["max_slippage_bps"] is False


def test_estimate_sweep_and_protection():
    b = make_book("X", mid=100, spread=0.2, qty=1, step=0.1)
    est = estimate_sweep(b, Side.BUY, 2)
    assert est.avg_price == pytest.approx((100.1 + 100.2) / 2)
    assert est.slippage_bps == pytest.approx(15, rel=1e-6)
    assert protection_limit(100, Side.SELL, 10) == pytest.approx(99.9)


# ------------------------------------------------------- spot / no short
def test_sell_without_position_rejected(risk, book, portfolio):
    d = risk.check(WorkingOrder("BTC/USDT", Side.SELL, qty=0.001), book, portfolio,
                   now=NOON_MS)
    assert not d.approved and rules(d)["no_short"] is False


def test_sell_exit_bypasses_edge_and_session(settings, filters, book):
    s = settings.model_copy(update={"session_filter_enabled": True,
                                    "session_hours_utc": "00-01"})
    rm = RiskManager(s, filters)
    pf = Portfolio(cash=80.0, initial_capital=100.0)
    pf.pos("BTC/USDT").qty = 0.0002
    pf.pos("BTC/USDT").avg_cost = 100_000
    pf.mark("BTC/USDT", 100_000)
    d = rm.check(WorkingOrder("BTC/USDT", Side.SELL), book, pf, now=NOON_MS)
    assert d.approved and d.qty == pytest.approx(0.0002)


# --------------------------------------------------------- kill switch
def test_daily_loss_trips_kill_switch_and_latches(risk, book):
    pf = Portfolio(cash=100.0)
    risk.on_equity(100.0, NOON_MS)
    pf.cash = 96.9                      # -3.1%
    d = risk.check(buy(), book, pf, now=NOON_MS + 1000)
    assert not d.approved and risk.kill_switch.tripped
    # dia seguinte: continua travado até resume explícito
    pf.cash = 100.0
    d2 = risk.check(buy(), book, pf, now=NOON_MS + DAY)
    assert not d2.approved and rules(d2)["kill_switch"] is False


def test_loss_under_limit_does_not_trip(risk):
    risk.on_equity(100.0, NOON_MS)
    assert not risk.on_equity(97.1, NOON_MS + 1)
    assert not risk.kill_switch.tripped


def test_kill_switch_resume_requires_token():
    ks = KillSwitch()
    ks.trip("teste")
    with pytest.raises(PermissionError):
        ks.resume("x", "change-me")      # token padrão nunca libera
    with pytest.raises(PermissionError):
        ks.resume("errado", "segredo")
    ks.resume("segredo", "segredo")
    assert not ks.tripped


def test_daily_tracker_resets_baseline_each_utc_day():
    t = DailyLossTracker(0.03)
    t.update(100, NOON_MS)
    assert t.update(110, NOON_MS + DAY) == 0.0
    assert t.start_equity == 110


# ---------------------------------------------------------- session filter
def test_session_filter_windows():
    f = SessionFilter([(7, 11), (22, 2)], enabled=True)
    h = lambda hh: NOON_MS - (14 * 3600 + 40 * 60) * 1000 + hh * 3600 * 1000
    assert f.is_open(h(8)) and not f.is_open(h(12))
    assert f.is_open(h(23)) and f.is_open(h(1)) and not f.is_open(h(3))
    assert SessionFilter([(7, 11)], enabled=False).is_open(h(3))


def test_session_filter_blocks_entries(settings, filters, book, portfolio):
    s = settings.model_copy(update={"session_filter_enabled": True,
                                    "session_hours_utc": "00-01"})
    d = RiskManager(s, filters).check(buy(), book, portfolio, now=NOON_MS)
    assert not d.approved and rules(d)["session_filter"] is False


# ---------------------------------------------------------- misc
def test_max_open_orders(risk, book, portfolio):
    d = risk.check(buy(), book, portfolio, open_orders=8, now=NOON_MS)
    assert not d.approved and rules(d)["max_open_orders"] is False


def test_limit_maker_crossing_rejected(risk, book, portfolio):
    o = buy(type=OrderType.LIMIT_MAKER, price=book.best_ask + 1)
    d = risk.check(o, book, portfolio, now=NOON_MS)
    assert not d.approved and rules(d)["post_only"] is False


def test_risk_state_schema(risk, portfolio):
    st = risk.state(portfolio, NOON_MS)
    assert st.dry_run and st.mode.value == "PAPER" and not st.kill_switch
    assert st.max_daily_loss_pct == 0.03 and st.edge_cost_multiplier == 2.0


def test_kill_switch_still_allows_reducing_sell(risk, book):
    pf = Portfolio(cash=80.0, initial_capital=100.0)
    pf.pos("BTC/USDT").qty = 0.0002
    pf.pos("BTC/USDT").avg_cost = 100_000
    pf.mark("BTC/USDT", 100_000)
    risk.kill_switch.trip("manual")
    assert not risk.check(buy(), book, pf, now=NOON_MS).approved
    d = risk.check(WorkingOrder("BTC/USDT", Side.SELL), book, pf, now=NOON_MS)
    assert d.approved and d.qty == pytest.approx(0.0002)
    # sem posição, a venda continua barrada (sem short)
    pf.pos("BTC/USDT").qty = 0
    assert not risk.check(WorkingOrder("BTC/USDT", Side.SELL), book, pf, now=NOON_MS).approved
