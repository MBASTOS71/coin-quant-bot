"""Teste de fumaça: Binance WS ao vivo -> risco -> paper broker (DRY_RUN).

Uso:  python -m scripts.paper_smoke --seconds 60

Conecta nos 4 pares, imprime topo do livro e, a cada 10 s, envia uma ordem
de compra de teste com edge fictício alto (só para exercitar risco + fills
simulados) e depois a vende. Nada é enviado à exchange.
"""
from __future__ import annotations

import argparse
import asyncio
import logging

from engine.config import Settings
from engine.connectors.binance_ws import BinanceSpotWS
from engine.connectors.exchange_info import load_filters
from engine.execution.order_queue import OrderQueue
from engine.execution.paper_broker import PaperBroker
from engine.execution.portfolio import Portfolio
from engine.execution.types import WorkingOrder
from engine.risk.manager import RiskManager
from engine.schemas import OrderBookL2, Side


async def main(seconds: int) -> None:
    s = Settings()
    assert not s.is_live, "smoke test só roda em PAPER"
    filters = load_filters(s.symbols)
    pf = Portfolio(cash=s.paper_starting_capital)
    broker = PaperBroker(pf, filters, s.taker_fee_bps, s.maker_fee_bps)
    risk = RiskManager(s, filters)

    def on_event(topic, model):
        if topic in ("trace", "fill"):
            print(f"[{topic}] {model.model_dump_json(exclude_none=True)[:220]}")

    ws = BinanceSpotWS(s.symbols)
    q = OrderQueue(broker, risk, ws.books, on_event=on_event)

    def on_market(ev):
        if isinstance(ev, OrderBookL2):
            broker.on_book(ws.books[ev.symbol])

    ws.on_event = on_market
    task = asyncio.create_task(ws.run())
    for i in range(seconds):
        await asyncio.sleep(1)
        if i % 5 == 0:
            line = "  ".join(f"{sym} {b.mid:.4f} ({b.spread_bps:.1f}bps)"
                             for sym, b in ws.books.items() if b.is_valid())
            print(f"t={i:>3}s msgs={ws.msg_count} {line}")
        if i and i % 10 == 0:
            sym = s.symbols[(i // 10 - 1) % len(s.symbols)]
            side = Side.BUY if pf.pos(sym).qty == 0 else Side.SELL
            q.process(WorkingOrder(sym, side, expected_edge_bps=100, reason="smoke"))
    ws.stop()
    await task
    print(f"equity={pf.equity:.4f} cash={pf.cash:.4f} fees={pf.fees_paid:.4f} "
          f"reconnects={ws.reconnects}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    p = argparse.ArgumentParser()
    p.add_argument("--seconds", type=int, default=60)
    asyncio.run(main(p.parse_args().seconds))
