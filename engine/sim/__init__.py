"""Fontes de mercado: live (Binance WS, Alpaca ou OANDA conforme EXCHANGE), replay (histórico) e synthetic."""
from __future__ import annotations

from engine.sim.source import MarketEvent, MarketSource


def build_source(settings) -> MarketSource:
    kind = settings.data_source.lower()
    syms = settings.symbols
    if kind == "live":
        from engine.markets import market_of
        market = market_of(getattr(settings, "exchange", "binance"))
        if market == "alpaca":
            from engine.connectors.alpaca_ws import AlpacaSource
            return AlpacaSource(syms, settings.alpaca_api_key, settings.alpaca_api_secret,
                                settings.alpaca_feed)
        if market == "kraken_fx":
            from engine.connectors.kraken_fx import KrakenFxSource
            return KrakenFxSource(syms)
        if market == "oanda":
            from engine.connectors.oanda_stream import OandaSource
            return OandaSource(syms, settings.oanda_api_token, settings.oanda_account_id,
                               settings.oanda_env)
        try:  # conector oficial da frente de conectores, se existir
            from engine.connectors.binance_ws import BinanceSource  # type: ignore
            return BinanceSource(syms)
        except ImportError:
            from engine.sim.live import LiveSource
            return LiveSource(syms)
    if kind == "replay":
        from engine.sim.replay import ReplaySource
        return ReplaySource(syms, settings.replay_path, settings.replay_speed)
    if kind == "synthetic":
        from engine.sim.synthetic import SyntheticSource
        return SyntheticSource(syms, speed=settings.replay_speed or 1.0)
    raise ValueError(f"DATA_SOURCE inválido: {settings.data_source}")


__all__ = ["MarketEvent", "MarketSource", "build_source"]
