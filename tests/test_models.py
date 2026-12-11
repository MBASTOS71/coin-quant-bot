import math

import numpy as np
import pytest

from engine.models.edge import EdgeConfig, compute_edge, estimate_slippage_bps
from engine.models.hedge import DynamicHedger, HedgeConfig
from engine.models.inventory import Portfolio, SkewConfig, inventory_skew_bps
from engine.models.kalman import KalmanConfig, KalmanFilter, autocorr, book_imbalance, microprice
from engine.models.metrics import ClosedTrade, PerformanceTracker, payoff_bowtie
from engine.models.types import Side
from engine.models.vwap import FillVWAP, RollingVWAP
from engine.schemas import KalmanState, PriceLevel

from tests.quant_helpers import make_book


# ----------------------------------------------------------------- microprice
def test_microprice_pulls_toward_heavy_side():
    bal = make_book(bid_qty=1, ask_qty=1, depth_qty=1)
    buy_pressure = make_book(bid_qty=9, ask_qty=1, depth_qty=1)
    assert microprice(bal) == pytest.approx(bal.mid)
    assert microprice(buy_pressure) > bal.mid
    assert book_imbalance(buy_pressure) > 0 > book_imbalance(make_book(bid_qty=1, ask_qty=9, depth_qty=1))


# ----------------------------------------------------------------- Kalman
def test_kalman_converges_on_constant_price():
    kf = KalmanFilter(KalmanConfig(adaptive_q=False))
    for i in range(300):
        st = kf.update(float(i), 100.0)
    assert st.fair == pytest.approx(100.0, rel=1e-9)
    assert abs(st.slope_bps_s) < 1e-6


def test_kalman_innovations_are_white_and_unit_variance_on_random_walk():
    rng = np.random.default_rng(0)
    sig = 2e-4
    logp = math.log(100.0) + np.cumsum(sig * rng.standard_normal(5000))
    obs = logp + 5e-5 * rng.standard_normal(5000)
    kf = KalmanFilter(KalmanConfig(trend=False, q_level=sig**2, r_floor=(5e-5) ** 2, spread_r_mult=0, adaptive_q=False, acf_window=4000))
    zs = [kf.update(float(i), math.exp(y)).std_innovation for i, y in enumerate(obs)]
    zs = np.array(zs[500:])
    assert 0.8 < zs.std() < 1.2
    assert max(abs(a) for a in kf.acf(10)) < 0.08
    assert 0 < kf.state.gain < 1


def test_kalman_trend_detects_drift_and_forecasts_ahead():
    kf = KalmanFilter(KalmanConfig(horizon_s=60))
    for i in range(2000):
        st = kf.update(float(i), 100.0 * math.exp(1e-4 * i))  # +1 bps/s
    assert st.slope_bps_s == pytest.approx(1.0, rel=0.2)
    assert st.fair_forecast > st.fair


def test_kalman_schema_roundtrip():
    kf = KalmanFilter()
    kf.update_book(make_book(ts=1_000))
    est = kf.update_book(make_book(ts=2_000, bid=100.02, ask=100.03))
    s = est.to_schema("BTC/USDT")
    assert isinstance(s, KalmanState) and s.ts == 2_000 and s.variance > 0


def test_autocorr_detects_ar1():
    rng = np.random.default_rng(1)
    x = np.zeros(4000)
    for i in range(1, 4000):
        x[i] = 0.7 * x[i - 1] + rng.standard_normal()
    assert autocorr(x, 1)[0] == pytest.approx(0.7, abs=0.05)


# ----------------------------------------------------------------- Edge
def test_slippage_walks_the_book():
    levels = [PriceLevel(price=100.0, qty=1.0), PriceLevel(price=101.0, qty=1.0)]
    assert estimate_slippage_bps(levels, 50.0) == 0.0
    assert estimate_slippage_bps(levels, 150.0) > 0
    assert estimate_slippage_bps(levels, 1e6) == float("inf")


def test_edge_gate_requires_2x_roundtrip_cost():
    cfg = EdgeConfig(taker_fee_bps=10, cost_multiple=2, max_slippage_bps=10, min_notional=10)
    book = make_book(bid=100.0, ask=100.0, bid_qty=100, ask_qty=100)  # sem slippage
    # custo ida+volta = 20 bps -> exige 40 bps
    assert not compute_edge(book, 100.0 * (1 + 39e-4), Side.BUY, 20, cfg).passes
    r = compute_edge(book, 100.0 * (1 + 41e-4), Side.BUY, 20, cfg)
    assert r.passes and r.cost_bps == pytest.approx(20) and r.required_bps == pytest.approx(40)
    assert r.net_bps == pytest.approx(r.gross_bps - 20)


def test_edge_blocks_min_notional_and_slippage():
    cfg = EdgeConfig()
    book = make_book(bid=100, ask=100, ask_qty=0.05, depth_qty=0.05, step=1.0)
    fair = 120.0
    assert "mínimo" in compute_edge(book, fair, Side.BUY, 5, cfg).reason
    r = compute_edge(book, fair, Side.BUY, 15, cfg)  # 15 USDT atravessa 3 níveis de 1.0
    assert not r.passes and "slippage" in r.reason


def test_sell_edge_sign():
    book = make_book(bid=100, ask=100.01)
    assert compute_edge(book, 99.0, Side.SELL, 20, EdgeConfig()).gross_bps > 0


# ----------------------------------------------------------------- VWAP
def test_rolling_vwap_window():
    v = RollingVWAP(window_s=10)
    v.update(0, 100, 1)
    v.update(5, 110, 1)
    assert v.value == pytest.approx(105)
    v.update(20, 120, 2)
    assert v.value == pytest.approx(120)
    f = FillVWAP()
    f.add("BUY", 10, 1)
    f.add("BUY", 20, 1)
    assert f.buy == 15 and f.sell is None


# ----------------------------------------------------------------- inventário
def test_portfolio_fill_pnl_fees_and_matching():
    p = Portfolio(cash=100, initial_equity=100)
    p.apply_fill("BTC/USDT", Side.BUY, 0.2, 100.0, 10, ts=0)  # 20 USDT + 0.02 taxa
    assert p.cash == pytest.approx(79.98)
    assert p.matched_inventory() == 0.0
    assert p.position_imbalance({"BTC/USDT": 100.0}) == 1.0  # tudo num ativo só
    p.apply_fill("ETH/USDT", Side.BUY, 1.0, 10.0, 10, ts=0)
    assert p.position_imbalance({"BTC/USDT": 100.0, "ETH/USDT": 10.0}) == pytest.approx(10 / 30)
    p.apply_fill("ETH/USDT", Side.SELL, 1.0, 10.0, 10, ts=0)
    r = p.apply_fill("BTC/USDT", Side.SELL, 0.2, 101.0, 10, ts=1)
    assert r.realized_pnl == pytest.approx(0.2 * 101 * (1 - 1e-3) - 20.02)
    assert p.matched_inventory() == pytest.approx(1.0)
    assert p.equity({}) == pytest.approx(100 + r.realized_pnl + p.positions["ETH/USDT"].realized_pnl)


def test_portfolio_never_shorts_nor_overspends():
    p = Portfolio(cash=10, initial_equity=10)
    with pytest.raises(ValueError):
        p.apply_fill("SOL/USDT", Side.BUY, 1, 20.0, 10, 0)
    with pytest.raises(ValueError):
        p.apply_fill("SOL/USDT", Side.SELL, 1, 20.0, 10, 0)


def test_inventory_skew_lowers_fair_when_long():
    cfg = SkewConfig()
    assert inventory_skew_bps(0.0, 1e-8, cfg) == 0
    assert inventory_skew_bps(1.0, 1e-8, cfg) < 0
    assert inventory_skew_bps(1.0, 1.0, cfg) == -cfg.max_skew_bps


# ----------------------------------------------------------------- hedge
def test_hedge_disabled_by_default(monkeypatch):
    monkeypatch.delenv("HEDGE_ENABLED", raising=False)
    h = DynamicHedger()
    assert not h.cfg.enabled
    assert h.intent({"ETH/USDT": 20.0}).action == "DISABLED"


def test_hedge_beta_and_rebalance_when_enabled():
    h = DynamicHedger(HedgeConfig(enabled=True, ewma_lambda=0.9))
    rng = np.random.default_rng(3)
    btc, eth = 100.0, 10.0
    for _ in range(500):
        r = 1e-3 * rng.standard_normal()
        btc *= math.exp(r)
        eth *= math.exp(2 * r)
        h.on_prices({"BTC/USDT": btc, "ETH/USDT": eth})
    it = h.intent({"ETH/USDT": 20.0})
    assert it.betas["ETH/USDT"] == pytest.approx(2.0, rel=0.05)
    assert it.action == "REBALANCE" and it.target_notional == pytest.approx(-40, rel=0.05)


# ----------------------------------------------------------------- métricas
def test_performance_summary_and_bowtie():
    perf = PerformanceTracker()
    perf.mark(0)
    for i, pnl in enumerate([1.0, -0.5, 2.0, 0.3]):
        px_out = 100 * (1 + pnl / 20)
        perf.on_close(ClosedTrade("BTC/USDT", 0, 900 * (i + 1), 100, px_out, 0.2, pnl))
    perf.mark(3600)
    s = perf.summary()
    assert s["trades"] == 4 and s["win_rate_pct"] == 75.0
    assert s["pnl_median"] == pytest.approx(0.65) and s["trades_per_hour"] == pytest.approx(4.0)
    b = payoff_bowtie(perf.trades, n_bins=4)
    assert len(b["points"]) == 4 and sum(x["n"] for x in b["bins"]) == 4
