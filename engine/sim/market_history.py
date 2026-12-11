"""Histórico de 1 minuto de ações/ETFs dos EUA e de câmbio, sem conta e sem chave.

Fonte: gráfico público do Yahoo Finance (candles de 1 minuto dos últimos ~30
dias, baixados em blocos de 7 dias). Os arquivos saem no mesmo formato do
histórico da Binance, então o backtest e o replay do motor funcionam iguais:

    data/replay_mercados/<ID>/klines-1m-YYYY-MM-DD.csv.gz
    colunas: ts_ms,open,high,low,close,volume

Ações: só o pregão regular (9h30-16h de Nova York).
Câmbio: pares com o dólar na frente (USD/JPY...) são salvos invertidos
(JPY/USD), como o motor opera.

    python -m engine.sim.market_history --market acoes --days 30
    python -m engine.sim.market_history --market cambio --days 30
"""
from __future__ import annotations

import argparse
import datetime as dt
import time
from collections import defaultdict
from pathlib import Path

import httpx

from engine.markets import FX_SYMBOLS, STOCK_SYMBOLS, base_of, oanda_instrument, us_regular_session
from engine.sim.history import _write, out_path

CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def yahoo_ticker(symbol: str, market: str) -> tuple[str, bool]:
    """(ticker do Yahoo, inverter?)."""
    if market == "acoes":
        return base_of(symbol).replace(".", "-"), False
    if base_of(symbol) == "XAU":
        return "GC=F", False  # ouro: futuro COMEX (segue o ouro à vista de perto)
    inst, inverted = oanda_instrument(symbol)
    a, b = inst.split("_")
    return (f"{b}=X" if a == "USD" else f"{a}{b}=X"), inverted


def fetch_1m(client: httpx.Client, ticker: str, start: int, end: int) -> list[list]:
    r = client.get(CHART.format(ticker), params={
        "interval": "1m", "period1": start, "period2": end, "includePrePost": "false"})
    r.raise_for_status()
    res = (r.json().get("chart") or {}).get("result") or []
    if not res or not res[0].get("timestamp"):
        return []
    q = res[0]["indicators"]["quote"][0]
    rows = []
    for i, t in enumerate(res[0]["timestamp"]):
        o, h, l, c = (q[k][i] for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c) or min(o, h, l, c) <= 0:
            continue
        rows.append([int(t) * 1000, o, h, l, c, q.get("volume", [0] * (i + 1))[i] or 0])
    return rows


def download(symbols: list[str], market: str, days: int = 30,
             out: str | Path = "data/replay_mercados", log=print) -> Path:
    root = Path(out)
    now = int(time.time())
    # Yahoo guarda ~30 dias de candles de 1 min; pedidos de no máximo 7 dias
    first = now - min(days, 29) * 86_400
    with httpx.Client(timeout=30, headers=UA, follow_redirects=True) as c:
        for sym in symbols:
            ticker, inverted = yahoo_ticker(sym, market)
            rows, cur = [], first
            while cur < now:
                nxt = min(cur + 7 * 86_400, now)
                try:
                    rows += fetch_1m(c, ticker, cur, nxt)
                except httpx.HTTPError as e:
                    log(f"  {sym}: falha {cur}-{nxt} ({e.__class__.__name__})")
                cur = nxt
            by_day: dict[dt.date, dict[int, list]] = defaultdict(dict)
            for ts, o, h, l, cl, v in rows:
                if market == "acoes" and not us_regular_session(ts):
                    continue
                if inverted:  # USD/JPY -> JPY/USD: máxima e mínima trocam de lugar
                    o, h, l, cl = 1 / o, 1 / l, 1 / h, 1 / cl
                day = dt.datetime.fromtimestamp(ts / 1000, dt.timezone.utc).date()
                by_day[day][ts] = [ts, f"{o:.10g}", f"{h:.10g}", f"{l:.10g}", f"{cl:.10g}", v]
            today = dt.datetime.now(dt.timezone.utc).date()
            n = 0
            for day, bars in sorted(by_day.items()):
                if day >= today:
                    continue  # só dias completos
                n += _write(out_path(root, sym, "klines", day, "1m"),
                            ["ts_ms", "open", "high", "low", "close", "volume"],
                            [bars[k] for k in sorted(bars)])
            log(f"{sym} ({ticker}{', invertido' if inverted else ''}): "
                f"{n} candles de 1 min em {sum(1 for d in by_day if d < today)} dia(s)")
    return root


def default_symbols(market: str) -> list[str]:
    return list(STOCK_SYMBOLS if market == "acoes" else FX_SYMBOLS)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--market", choices=["acoes", "cambio"], required=True)
    ap.add_argument("--symbols", help="padrão: lista do mercado em engine/markets.py")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--out", default="data/replay_mercados")
    a = ap.parse_args(argv)
    syms = [s.strip().upper() for s in a.symbols.split(",")] if a.symbols else default_symbols(a.market)
    download(syms, a.market, a.days, a.out)


if __name__ == "__main__":
    main()
