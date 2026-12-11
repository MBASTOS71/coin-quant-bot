"""Processo do engine: fonte de mercado → pipeline (modelos/risco/execução) → Redis.

    python -m engine.main

O pipeline quantitativo é plugável: se existir `engine/pipeline.py` com
`build_pipeline(settings, bus)` retornando um objeto com `async on_event(ev)`,
cada MarketEvent (sem throttle) é entregue a ele. Sem pipeline, o engine só
publica dados de mercado — suficiente para o dashboard e para testes.
"""
from __future__ import annotations

import asyncio
import logging
import signal
import time

import redis.asyncio as aioredis

from engine.bus import Bus
from engine.config import Settings, get_settings
from engine.sim import MarketEvent, build_source

log = logging.getLogger("engine")

# Máx de mensagens por segundo, por (tópico, símbolo), publicadas no Redis.
DEFAULT_RATES = {"tick": 10.0, "book": 4.0, "trade": 20.0}


class Throttle:
    def __init__(self, rates: dict[str, float]):
        self.min_dt = {k: 1.0 / v for k, v in rates.items() if v > 0}
        self.last: dict[tuple[str, str], float] = {}

    def allow(self, topic: str, symbol: str, now: float | None = None) -> bool:
        gap = self.min_dt.get(topic)
        if gap is None:
            return True
        now = time.monotonic() if now is None else now
        key = (topic, symbol)
        if now - self.last.get(key, -1e9) >= gap:
            self.last[key] = now
            return True
        return False


def load_pipeline(settings: Settings, bus: Bus):
    try:
        from engine.pipeline import build_pipeline  # type: ignore
    except ImportError:
        log.warning("engine.pipeline ausente: publicando apenas dados de mercado")
        return None
    return build_pipeline(settings, bus)


async def heartbeat(bus: Bus) -> None:
    seq = 0
    while True:
        await bus.publish("heartbeat", {"seq": seq})
        seq += 1
        await asyncio.sleep(1)


def _save_now(pipeline, settings: Settings) -> None:
    from engine.persistence import save_state
    try:
        save_state(pipeline, settings.state_path)
    except Exception:
        log.exception("falha ao salvar estado em %s", settings.state_path)


async def _autosave(pipeline, settings: Settings) -> None:
    while True:
        await asyncio.sleep(settings.state_save_s)
        _save_now(pipeline, settings)


async def run(settings: Settings) -> None:
    log.info("engine: modo=%s dry_run=%s fonte=%s símbolos=%s",
             settings.mode, settings.dry_run, settings.data_source, settings.symbols)
    if settings.is_live:
        log.warning("!!! LIVE TRADING HABILITADO — dinheiro real !!!")
    r = aioredis.from_url(settings.redis_url)
    bus = Bus(r)
    rates = dict(DEFAULT_RATES, tick=settings.ws_max_hz)
    throttle = Throttle(rates)
    pipeline = None
    if settings.state_path:
        from engine.persistence import load_state
        pipeline = load_state(settings.state_path, settings, bus)
    if pipeline is None:
        pipeline = load_pipeline(settings, bus)
    saver = None
    if settings.state_path and pipeline is not None:
        saver = asyncio.create_task(_autosave(pipeline, settings))
    source = build_source(settings)
    hb = asyncio.create_task(heartbeat(bus))
    try:
        ev: MarketEvent
        async for ev in source.stream():
            if pipeline is not None:
                await pipeline.on_event(ev)
            if throttle.allow(ev.topic, ev.symbol):
                await bus.publish(ev.topic, ev.data, ev.symbol)
    finally:
        hb.cancel()
        if saver is not None:
            saver.cancel()
            _save_now(pipeline, settings)
        await source.close()
        await r.aclose()


def main() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    loop = asyncio.new_event_loop()
    task = loop.create_task(run(settings))
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, task.cancel)
        except NotImplementedError:
            pass
    try:
        loop.run_until_complete(task)
    except asyncio.CancelledError:
        log.info("engine: encerrado")


if __name__ == "__main__":
    main()
