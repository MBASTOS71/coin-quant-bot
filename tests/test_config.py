import pytest

from engine.config import Settings


def test_defaults_are_safe(monkeypatch):
    s = Settings(_env_file=None)
    assert s.dry_run is True and s.is_live is False and s.mode == "PAPER"
    assert s.paper_starting_capital == 100
    assert s.max_position_pct == 0.20 and s.max_daily_loss_pct == 0.03
    assert s.max_slippage_bps == 10 and s.edge_cost_multiplier == 2.0
    assert s.min_notional_usd == 10 and s.hedge_enabled is False
    assert s.symbols == ["BTC/USDT", "ETH/USDT", "SOL/USDT", "SUI/USDT"]


def test_symbols_from_env(monkeypatch):
    monkeypatch.setenv("SYMBOLS", "btc/usdt, sui/usdt")
    assert Settings(_env_file=None).symbols == ["BTC/USDT", "SUI/USDT"]


def test_live_requires_token():
    with pytest.raises(ValueError):
        Settings(_env_file=None, dry_run=False, live_trading=True)


def test_live_flag_ignored_while_dry_run():
    s = Settings(_env_file=None, dry_run=True, live_trading=True)
    assert s.is_live is False


def test_public_dict_hides_secrets():
    d = Settings(_env_file=None, binance_api_key="k", binance_api_secret="s").public_dict()
    assert "binance_api_key" not in d and "binance_api_secret" not in d
    assert "kill_resume_token" not in d and d["mode"] == "PAPER"


def test_edge_multiplier_floor():
    with pytest.raises(ValueError):
        Settings(_env_file=None, edge_cost_multiplier=0.5)
