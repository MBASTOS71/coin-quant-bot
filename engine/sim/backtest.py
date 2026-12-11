"""Backtest acelerado com dados históricos recentes da Binance Spot.

Um comando baixa os dados (se ainda não estiverem em disco), roda a estratégia
completa do motor (Kalman → Edge → travas de risco → execução taker com taxa)
sobre a banca simulada e imprime o relatório em segundos:

    python -m engine.sim.backtest                       # últimos 3 dias, candles 1m, 4 pares (~5-10 s)
    python -m engine.sim.backtest --days 1 --interval 1s  # mais resolução (~10 s)
    python -m engine.sim.backtest --interval aggTrades --symbols SOL/USDT
    python -m engine.sim.backtest --no-download --json  # só dados locais, saída JSON

Execução simulada: a ordem gerada num livro é preenchida no próximo livro do
mesmo símbolo (1 update de latência), caminhando nos níveis; compra com
slippage acima de MAX_SLIPPAGE_BPS é rejeitada. Taxa cobrada em cada perna
(padrão 0,10%). Limites (20%/posição, kill switch 3%/dia, edge ≥ 2× custos,
min notional 10 USDT, compounding) vêm do .env / engine/config.py.

Limitação: o livro L2 histórico não é público, então o livro é sintetizado
em torno de cada preço real (spread típico do ativo, profundidade simétrica).
Preços, volatilidade e taxas são reais; microestrutura (fila, spread real,
desbalanço do livro) não. Trate o resultado como teste de sanidade da
estratégia e do risco, não como previsão de lucro. Para medir edge real,
rode em paper ao vivo (DATA_SOURCE=live).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from engine.config import Settings, get_settings
from engine.schemas import OrderBookL2, Side
from engine.sim.book_synth import BookSynth
from engine.sim.history import ensure_data
from engine.sim.replay import iter_events
from engine.sim.source import MarketEvent


def _load_motor():
    try:
        from engine.backtest.run import fill_price
        from engine.strategy.continuous import ContinuousStrategy, StrategyConfig
    except ImportError as e:  # motor ainda não está nesta branch
        raise SystemExit(
            "O backtest precisa do motor quant (engine/strategy, engine/models, "
            f"engine/backtest). Módulo ausente: {e.name}. Faça merge do PR do motor.")
    return fill_price, ContinuousStrategy, StrategyConfig


@dataclass
class Report:
    start: str
    end: str
    hours: float
    symbols: list[str]
    data: str
    books: int
    elapsed_s: float
    capital_usd: float
    fee_bps: float
    equity_usd: float
    return_pct: float
    net_pnl_usd: float
    realized_pnl_usd: float
    unrealized_pnl_usd: float
    fees_usd: float
    gross_pnl_usd: float            # PnL antes das taxas
    trades: int
    fills: int
    rejected: int
    win_rate_pct: float
    avg_trade_usd: float
    median_trade_usd: float
    profit_factor: Optional[float]
    trades_per_hour: float
    max_drawdown_pct: float
    max_drawdown_usd: float
    daily_kill: bool
    open_positions: dict[str, float]
    per_symbol_realized_usd: dict[str, float]
    buy_hold_return_pct: float      # benchmark: 100% investido, pesos iguais
    decisions: dict[str, int] = field(default_factory=dict)
    trace_tail: list[str] = field(default_factory=list)


def run_backtest(events: Iterable[MarketEvent], settings: Settings,
                 fee_bps: Optional[float] = None, capital: Optional[float] = None,
                 equity_every_s: float = 60.0, trace_lines: int = 10,
                 data_label: str = "") -> tuple[Report, list[tuple[int, float]]]:
    fill_price, ContinuousStrategy, StrategyConfig = _load_motor()
    cfg = StrategyConfig.from_settings(settings)
    if fee_bps is not None:
        cfg.edge.taker_fee_bps = fee_bps
    if capital is not None:
        cfg.initial_capital = capital
    strat = ContinuousStrategy(cfg)
    fee = cfg.edge.taker_fee_bps

    pending: dict[str, object] = {}
    first_px: dict[str, float] = {}
    last_px: dict[str, float] = {}
    curve: list[tuple[int, float]] = []
    peak, mdd_pct, mdd_usd = cfg.initial_capital, 0.0, 0.0
    next_sample = None
    rejected = books = 0
    t0_ts = t1_ts = None
    t_start = time.perf_counter()

    for ev in events:
        sym = ev.symbol
        if ev.topic == "trade":
            tr = ev.data
            strat.on_trade(sym, tr.ts, tr.price, tr.qty)
            continue
        if ev.topic != "book":
            continue
        book: OrderBookL2 = ev.data
        books += 1
        t0_ts = book.ts if t0_ts is None else t0_ts
        t1_ts = book.ts
        first_px.setdefault(sym, book.mid)
        last_px[sym] = book.mid

        sig = pending.pop(sym, None)
        if sig is not None:
            px, slip = fill_price(book, sig.side, sig.qty)
            if not math.isfinite(px) or (sig.side is Side.BUY and slip > cfg.edge.max_slippage_bps):
                strat.on_reject(sym, book.ts, f"slippage real {slip:.1f}bps")
                rejected += 1
            else:
                qty = sig.qty
                if sig.side is Side.BUY:
                    qty = min(qty, strat.portfolio.cash / (px * (1 + fee / 1e4)))
                if qty > 0:
                    strat.on_fill(sym, sig.side, qty, px, book.ts)
        new = strat.on_book(book)
        if new is not None:
            pending[sym] = new

        eq = strat.portfolio.equity(strat.marks)
        if eq > peak:
            peak = eq
        dd = peak - eq
        if dd > mdd_usd:
            mdd_usd, mdd_pct = dd, dd / peak * 100
        if next_sample is None or book.ts >= next_sample:
            curve.append((book.ts, eq))
            next_sample = book.ts + int(equity_every_s * 1000)

    elapsed = time.perf_counter() - t_start
    if t0_ts is None:
        raise SystemExit("Nenhum livro processado: verifique os dados de replay.")
    eq = strat.portfolio.equity(strat.marks)
    curve.append((t1_ts, eq))
    perf = strat.perf.summary()
    an = strat.analytics()
    fees = an["fees_paid_usd"]
    realized = strat.portfolio.realized_pnl()
    unreal = strat.portfolio.unrealized_pnl(strat.marks)
    bh = [last_px[s] / first_px[s] - 1 for s in first_px]
    iso = lambda ms: dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    rep = Report(
        start=iso(t0_ts), end=iso(t1_ts), hours=(t1_ts - t0_ts) / 3.6e6,
        symbols=list(cfg.symbols), data=data_label, books=books, elapsed_s=elapsed,
        capital_usd=cfg.initial_capital, fee_bps=fee,
        equity_usd=eq, return_pct=(eq / cfg.initial_capital - 1) * 100,
        net_pnl_usd=eq - cfg.initial_capital, realized_pnl_usd=realized,
        unrealized_pnl_usd=unreal, fees_usd=fees,
        gross_pnl_usd=eq - cfg.initial_capital + fees,
        trades=perf["trades"], fills=perf["fills"], rejected=rejected,
        win_rate_pct=perf["win_rate_pct"], avg_trade_usd=perf["pnl_mean"],
        median_trade_usd=perf["pnl_median"], profit_factor=perf["profit_factor"],
        trades_per_hour=perf["trades_per_hour"],
        max_drawdown_pct=mdd_pct, max_drawdown_usd=mdd_usd,
        daily_kill=bool(an["daily_kill"]),
        open_positions={s: p.qty for s, p in strat.portfolio.positions.items() if p.qty > 0},
        per_symbol_realized_usd={s: p.realized_pnl for s, p in strat.portfolio.positions.items()},
        buy_hold_return_pct=(sum(bh) / len(bh) * 100) if bh else 0.0,
        decisions=dict(an["decision_counts"]),
        trace_tail=list(strat.trace.lines(trace_lines)),
    )
    return rep, curve


def format_report(r: Report) -> str:
    pf = "n/a" if r.profit_factor is None else f"{r.profit_factor:.2f}"
    lines = [
        "=" * 64,
        "BACKTEST — banca simulada (paper, DRY_RUN)",
        "=" * 64,
        f"Período        : {r.start} → {r.end}  ({r.hours:.1f} h)",
        f"Dados          : {r.data}  | {r.books:,} livros em {r.elapsed_s:.1f}s".replace(",", "."),
        f"Pares          : {', '.join(r.symbols)}",
        f"Taxa por perna : {r.fee_bps / 100:.2f}%",
        "-" * 64,
        f"Banca inicial  : {r.capital_usd:10.2f} USDT",
        f"Equity final   : {r.equity_usd:10.4f} USDT   ({r.return_pct:+.2f}%)",
        f"PnL líquido    : {r.net_pnl_usd:+10.4f} USDT   (realizado {r.realized_pnl_usd:+.4f}, aberto {r.unrealized_pnl_usd:+.4f})",
        f"Taxas pagas    : {r.fees_usd:10.4f} USDT   (PnL bruto antes das taxas {r.gross_pnl_usd:+.4f})",
        f"Max drawdown   : {r.max_drawdown_pct:9.2f}%   ({r.max_drawdown_usd:.4f} USDT)",
        f"Kill switch dia: {'ACIONADO' if r.daily_kill else 'não acionado'}",
        "-" * 64,
        f"Trades fechados: {r.trades}  (fills {r.fills}, rejeitados {r.rejected})  | {r.trades_per_hour:.2f}/h",
        f"Win rate       : {r.win_rate_pct:.1f}%   | PnL/trade média {r.avg_trade_usd:+.4f}  mediana {r.median_trade_usd:+.4f}  | PF {pf}",
        f"Buy & hold     : {r.buy_hold_return_pct:+.2f}% (referência, pesos iguais, sem taxas)",
    ]
    if r.per_symbol_realized_usd:
        lines.append("Por par        : " + "  ".join(
            f"{s.split('/')[0]} {v:+.4f}" for s, v in r.per_symbol_realized_usd.items()))
    if r.open_positions:
        lines.append("Posições abertas: " + ", ".join(f"{s} {q:.6g}" for s, q in r.open_positions.items()))
    if r.decisions:
        lines.append(f"Decisões       : {r.decisions}")
    if r.trace_tail:
        lines += ["-" * 64, "Decision Trace (últimas linhas):", *r.trace_tail]
    lines += ["=" * 64,
              "Livro L2 sintetizado sobre preços reais: teste de sanidade, não previsão de lucro."]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    for stream in (sys.stdout, sys.stderr):  # console do Windows (cp1252) quebra em "→"
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--symbols", help="padrão: SYMBOLS do .env")
    ap.add_argument("--days", type=int, default=3, help="dias completos até ontem (UTC)")
    ap.add_argument("--interval", default="1m",
                    choices=["1s", "1m", "5m", "aggTrades"],
                    help="resolução: candles 1m (padrão), 1s, 5m ou aggTrades (mais lento)")
    ap.add_argument("--capital", type=float, help="padrão: PAPER_STARTING_CAPITAL (100)")
    ap.add_argument("--fee-bps", type=float, help="padrão: TAKER_FEE_BPS (10 = 0,10%%)")
    ap.add_argument("--book-ms", type=int, default=None,
                    help="intervalo mínimo entre livros por par, ms (padrão: 5000 em 1s/aggTrades, "
                         "senão um livro por preço)")
    ap.add_argument("--data-dir", default=None, help="padrão: REPLAY_PATH")
    ap.add_argument("--no-download", action="store_true", help="usa só dados locais")
    ap.add_argument("--equity-csv", help="salva a curva de equity neste CSV")
    ap.add_argument("--trace", type=int, default=10, help="linhas finais do Decision Trace")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    s = get_settings()
    symbols = [x.strip().upper() for x in a.symbols.split(",")] if a.symbols else s.symbols
    s = s.model_copy(update={"symbols": symbols})
    root = Path(a.data_dir or s.replay_path)
    kind = "aggTrades" if a.interval == "aggTrades" else "klines"
    interval = "1m" if kind == "aggTrades" else a.interval
    log = (lambda *x: print(*x, file=sys.stderr)) if a.json else print

    if not a.no_download:
        log(f"Baixando/verificando {a.days} dia(s) de {a.interval} da Binance em {root}/ ...")
        try:
            ensure_data(symbols, a.days, kind, interval, root, log=log)
        except Exception as e:
            log(f"Falha no download ({e.__class__.__name__}: {e}). Tentando com dados locais.")

    book_ms = a.book_ms if a.book_ms is not None else (
        5000 if a.interval in ("1s", "aggTrades") else 0)
    synth = BookSynth(levels=5, noise=False)
    events = iter_events(symbols, root, book_ms, synth, prefer=a.interval, ticks=False)
    label = f"{s.exchange} {a.interval}" + ("" if a.no_download else f", {a.days}d")
    rep, curve = run_backtest(events, s, a.fee_bps, a.capital, trace_lines=a.trace,
                              data_label=label)

    if a.equity_csv:
        with open(a.equity_csv, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["ts_ms", "equity_usd"])
            w.writerows(curve)
    if a.json:
        print(json.dumps(asdict(rep), indent=2, ensure_ascii=False, default=float))
    else:
        print(format_report(rep))


if __name__ == "__main__":
    main()
