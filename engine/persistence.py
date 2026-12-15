"""Salva e restaura o estado da simulação PAPER em disco.

Permite que uma simulação longa (ex.: 30 dias) sobreviva a reinícios do PC:
saldo, posições, trades, métricas, limites de risco do dia e Decision Trace
voltam de onde pararam. Ligado por ``STATE_PATH`` (vazio = desligado).

O arquivo é um pickle escrito só por este processo, na máquina local. Nunca
carregue um arquivo de estado de origem desconhecida.

Ao restaurar após uma pausa longa (> ``MODEL_RESET_GAP_S``), o estado dos
modelos (Kalman, VWAP móvel, volatilidade) é reiniciado e volta a aquecer com
dados novos; a contabilidade (caixa, posições, PnL, trades) é mantida.
"""
from __future__ import annotations

import logging
import os
import pickle
import time
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("engine.persistence")

STATE_VERSION = 1
MODEL_RESET_GAP_S = 300.0


def _detach(p) -> dict:
    """Remove referências não serializáveis; devolve o necessário para religar."""
    saved = {
        "bus": p.bus,
        "subs": p.trace._subs,
        "fh": p.trace._fh,
        "on_fill": p.broker.on_fill,
        "on_event": p.queue.on_event,
        "q": p.queue._q,
        "out": p._out,
    }
    p.bus = None
    p.trace._subs = []
    p.trace._fh = None
    p.broker.on_fill = None
    p.queue.on_event = None
    p.queue._q = None
    p._out = []
    return saved


def _reattach(p, saved: dict) -> None:
    p.bus = saved["bus"]
    p.trace._subs = saved["subs"]
    p.trace._fh = saved["fh"]
    p.broker.on_fill = saved["on_fill"]
    p.queue.on_event = saved["on_event"]
    p.queue._q = saved["q"]
    p._out = saved["out"]


def save_state(pipeline, path: str | Path) -> None:
    """Grava o estado de forma atômica (arquivo temporário + rename)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    saved = _detach(pipeline)
    try:
        blob = pickle.dumps({
            "version": STATE_VERSION,
            "saved_at": time.time(),
            "symbols": list(pipeline.s.symbols),
            "capital": pipeline.s.paper_starting_capital,
            "pipeline": pipeline,
        }, protocol=pickle.HIGHEST_PROTOCOL)
    finally:
        _reattach(pipeline, saved)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "wb") as f:
        f.write(blob)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def load_state(path: str | Path, settings, bus: Any = None) -> Optional[Any]:
    """Restaura o pipeline salvo, ou None se não houver estado compatível."""
    import asyncio

    path = Path(path)
    if not path.exists():
        return None
    try:
        with open(path, "rb") as f:
            st = pickle.load(f)
    except Exception as e:
        log.warning("estado em %s ilegível (%s); começando do zero", path, e)
        return None
    if (st.get("version") != STATE_VERSION or st.get("symbols") != list(settings.symbols)
            or st.get("capital") != settings.paper_starting_capital):
        log.warning("estado em %s é de outra configuração (pares/banca); começando do zero", path)
        return None
    p = st["pipeline"]
    if settings.is_live or not settings.dry_run:
        raise RuntimeError("restauração de estado só é permitida em PAPER (DRY_RUN=true)")
    p.s = settings
    p.bus = bus
    p._out = []
    if not hasattr(p, "_maker_open"):  # estado salvo antes do modo maker
        p._maker_open = {}
    p._maker_open.clear()  # ordens abertas não sobrevivem ao reinício
    p.broker.open_orders.clear()
    p.queue._q = asyncio.Queue(maxsize=256)
    p.queue.on_event = p._emit
    p.trace.subscribe(lambda e: p._emit("trace", e))
    p.broker.on_fill = p._on_fill
    p.queue.wire_broker()

    strat = p.strategy
    for s in strat.sym.values():  # nenhuma ordem fica "pendente" de antes do reinício
        s.pending = False
    gap = time.time() - st.get("saved_at", 0)
    if gap > MODEL_RESET_GAP_S:
        fresh = type(strat)(strat.cfg)
        for sym, s in strat.sym.items():
            new = fresh.sym[sym]
            s.kf, s.vwap, s.sigma2 = new.kf, new.vwap, new.sigma2
            s.last_obs = s.last_obs_ts = None
            s.last_signal = None
        log.info("estado restaurado após %.0f min parado: modelos reiniciados (aquecendo)", gap / 60)
    eq = p.portfolio.equity
    log.info("estado PAPER restaurado de %s: equity %.4f USDT, %d trades", path, eq,
             strat.perf.summary().get("trades", 0))
    return p
