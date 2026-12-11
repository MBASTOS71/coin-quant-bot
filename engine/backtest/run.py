"""Backtest rápido: ``python -m engine.backtest.run [--hours 6] [--csv arquivo]``.

Executor simplificado (taker): a ordem do sinal é preenchida no próximo book do
mesmo símbolo (latência de 1 update), caminhando no livro; se o slippage real
passar de ``max_slippage_bps`` a ordem é rejeitada (slippage guard).

CSV opcional (ex.: dump de ``bookTicker``): colunas
``ts,symbol,bid,bid_qty,ask,ask_qty`` (ts em ms; um nível) para replay histórico.
"""
from __future__ import annotations

import argparse
import csv
import json
from typing import Iterable, Iterator

from engine.schemas import OrderBookL2, PriceLevel

from ..models.edge import estimate_slippage_bps
from ..models.types import BookSnapshot, OrderIntent, Side
from ..strategy.continuous import ContinuousStrategy, StrategyConfig
from ..trace.decision_trace import DecisionTrace
from .synthetic import SynthConfig, generate


def load_csv(path: str) -> Iterator[BookSnapshot]:
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            yield OrderBookL2(
                symbol=row["symbol"], ts=int(float(row["ts"])),
                bids=[PriceLevel(price=float(row["bid"]), qty=float(row["bid_qty"]))],
                asks=[PriceLevel(price=float(row["ask"]), qty=float(row["ask_qty"]))],
            )


def fill_price(book: BookSnapshot, side: Side, qty: float) -> tuple[float, float]:
    levels = book.asks if side is Side.BUY else book.bids
    remaining, cost = qty, 0.0
    for lvl in levels:
        take = min(remaining, lvl.qty)
        cost += take * lvl.price
        remaining -= take
        if remaining <= 1e-15:
            break
    if remaining > 1e-12:
        return float("nan"), float("inf")
    px = cost / qty
    return px, estimate_slippage_bps(levels, qty * px)


def run(books: Iterable[BookSnapshot], cfg: StrategyConfig, trace: DecisionTrace | None = None) -> ContinuousStrategy:
    strat = ContinuousStrategy(cfg, trace)
    pending: dict[str, OrderIntent] = {}
    for book in books:
        sig = pending.pop(book.symbol, None)
        if sig is not None:
            px, slip = fill_price(book, sig.side, sig.qty)
            if slip > cfg.edge.max_slippage_bps and sig.side is Side.BUY:
                strat.on_reject(book.symbol, book.ts, f"slippage real {slip:.1f}bps")
            else:
                qty = sig.qty
                if sig.side is Side.BUY:
                    max_qty = strat.portfolio.cash / (px * (1 + cfg.edge.taker_fee_bps / 1e4))
                    qty = min(qty, max_qty)
                strat.on_fill(book.symbol, sig.side, qty, px, book.ts)
        new = strat.on_book(book)
        if new is not None:
            pending[book.symbol] = new
    return strat


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Backtest rápido do motor quant (paper)")
    ap.add_argument("--hours", type=float, default=6.0)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--csv", help="replay de CSV ts,symbol,bid,bid_qty,ask,ask_qty")
    ap.add_argument("--fee-bps", type=float, default=10.0)
    ap.add_argument("--trace", type=int, default=15, help="últimas N linhas do Decision Trace")
    ap.add_argument("--trend-bps-s", type=float, default=0.6, help="drift dos regimes sintéticos (0 = passeio aleatório puro)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    cfg = StrategyConfig()
    cfg.edge.taker_fee_bps = a.fee_bps
    books = load_csv(a.csv) if a.csv else generate(cfg.symbols, SynthConfig(seconds=int(a.hours * 3600), seed=a.seed, trend_bps_s=a.trend_bps_s))
    strat = run(books, cfg)
    pf = strat.portfolio_schema()
    an = strat.analytics()
    if a.json:
        an.pop("bowtie", None)
        print(json.dumps({"portfolio": pf.model_dump(mode="json"), "analytics": an}, indent=2, default=float))
        return
    p = an["performance"]
    ret = (pf.equity_usd / pf.starting_equity_usd - 1) * 100
    print(f"Equity final : {pf.equity_usd:.4f} USDT ({ret:+.2f}%)  | taxas pagas {an['fees_paid_usd']:.4f}")
    print(f"Trades       : {p['trades']}  | win rate {p['win_rate_pct']:.1f}%  | trades/h {p['trades_per_hour']:.2f}")
    print(f"PnL/trade    : média {p['pnl_mean']:+.4f}  mediana {p['pnl_median']:+.4f}  | PF {p['profit_factor']}")
    print(f"Matched inv  : {pf.matched_inventory_pct * 100:.1f}%  | imbalance {pf.position_imbalance_pct * 100:.1f}%")
    print(f"Hedge        : {an['hedge']['action']} ({an['hedge']['reason']})")
    print(f"Decisões     : {an['decision_counts']}")
    for s in strat.cfg.symbols:
        k = strat.kalman_state(s)
        if k:
            print(f"Kalman {s:<9}: z={k.innovation_std:+.2f} K={k.gain:.3f} ACF1={an['kalman'][s]['acf'][0]:+.3f}")
    print("--- Decision Trace (últimas linhas) ---")
    for line in strat.trace.lines(a.trace):
        print(line)


if __name__ == "__main__":
    main()
