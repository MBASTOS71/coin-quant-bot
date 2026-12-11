import csv
import gzip

import pytest

from engine.config import Settings
from engine.sim.book_synth import BookSynth
from engine.sim.replay import discover, iter_events


def _klines(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ts_ms", "open", "high", "low", "close", "volume"])
        w.writerows(rows)


def test_klines_1s_one_trade_per_candle(tmp_path):
    _klines(tmp_path / "BTCUSDT" / "klines-1s-2026-12-10.csv.gz",
            [[0, 100, 101, 99, 100.5, 1], [1000, 100.5, 101, 100, 100.2, 1]])
    evs = list(iter_events(["BTC/USDT"], tmp_path, book_every_ms=0, ticks=False))
    trades = [e.data for e in evs if e.topic == "trade"]
    assert [t.price for t in trades] == [100.5, 100.2]
    assert [t.ts for t in trades] == [999, 1999]  # fechamento do candle
    assert sum(e.topic == "book" for e in evs) == 2
    assert not any(e.topic == "tick" for e in evs)


def test_discover_prefers_requested_interval(tmp_path):
    _klines(tmp_path / "SUIUSDT" / "klines-1s-2026-12-10.csv.gz", [[0, 1, 1, 1, 1, 1]])
    _klines(tmp_path / "SUIUSDT" / "klines-1m-2026-12-10.csv.gz", [[0, 1, 1, 1, 1, 1]])
    assert discover(tmp_path, "SUI/USDT", "1m")[0] == "klines-1m"
    assert discover(tmp_path, "SUI/USDT", "1s")[0] == "klines-1s"
    assert discover(tmp_path, "SUI/USDT")[0] == "klines-1s"


def test_book_synth_deterministic_is_symmetric():
    b = BookSynth(levels=5, noise=False).make("BTC/USDT", 0, 100.0)
    assert b.microprice == pytest.approx(b.mid)
    assert len(b.bids) == 5 and b.best_bid < b.best_ask


def test_backtest_end_to_end(tmp_path):
    pytest.importorskip("engine.strategy.continuous", reason="motor quant ainda não mergeado")
    from engine.sim.backtest import format_report, run_backtest

    import math, random
    rng, x, rows = random.Random(3), 0.0, []
    for i in range(3 * 1440):  # 3 dias de 1m com reversão à média forte
        o = 4 * math.exp(x)
        x = 0.9 * x + rng.gauss(0, 0.006)
        c = 4 * math.exp(x)
        rows.append([i * 60_000, o, max(o, c) * 1.0005, min(o, c) * 0.9995, c, 100])
    _klines(tmp_path / "SUIUSDT" / "klines-1m-2026-12-10.csv.gz", rows)
    s = Settings(_env_file=None, symbols=["SUI/USDT"])
    ev = iter_events(["SUI/USDT"], tmp_path, 0, BookSynth(levels=5, noise=False),
                     prefer="1m", ticks=False)
    rep, curve = run_backtest(ev, s, fee_bps=10.0, capital=100.0)
    assert rep.fills > 0 and rep.fees_usd > 0
    # taxa de 0,10% por perna sobre o volume negociado
    assert rep.fees_usd == pytest.approx(rep.gross_pnl_usd - rep.net_pnl_usd)
    assert rep.equity_usd == pytest.approx(100 + rep.net_pnl_usd)
    assert 0 <= rep.max_drawdown_pct < 100 and curve
    # kill switch diário de 3%: perda por dia limitada (com folga para a liquidação)
    assert rep.return_pct > -3 * 3 - 3
    assert "Equity final" in format_report(rep)
