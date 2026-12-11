"""Fontes de mercado: live (Binance WS), replay (histórico) e synthetic."""
from __future__ import annotations

from engine.sim.source import MarketEvent, MarketSource


def build_source(settings) -> MarketSource:
    kind = settings.data_source.lower()
    syms = settings.symbols
    if kind == "live":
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
