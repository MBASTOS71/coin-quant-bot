"""Download de histórico público da Binance Spot (sem chave de API).

Fontes:
  1. data.binance.vision  — dumps diários em ZIP (aggTrades e klines). Preferida.
  2. api.binance.com      — REST /api/v3/aggTrades e /api/v3/klines (fallback).

Saída normalizada (CSV gzip) em data/replay/<BASE><QUOTE>/:
  aggTrades-YYYY-MM-DD.csv.gz  colunas: ts_ms,price,qty,is_buyer_maker
  klines-<int>-YYYY-MM-DD.csv.gz colunas: ts_ms,open,high,low,close,volume  (int = 1s, 1m, ...)

Uso:
  python -m engine.sim.history --symbols BTC/USDT,SOL/USDT --days 2 --kind aggTrades
  python -m engine.sim.history --days 1 --kind klines --interval 1s
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import io
import zipfile
from pathlib import Path

import httpx

VISION = "https://data.binance.vision/data/spot/daily"
REST = "https://api.binance.com/api/v3"


def norm_ts(v: str | int | float) -> int:
    """Binance passou a usar microssegundos nos dumps spot desde 2025."""
    t = int(float(v))
    if t > 10**14:      # µs
        t //= 1000
    return t


def sym_id(symbol: str) -> str:
    return symbol.replace("/", "").upper()


INTERVAL_MS = {"1s": 1_000, "1m": 60_000, "3m": 180_000, "5m": 300_000,
               "15m": 900_000, "1h": 3_600_000}


def out_path(root: Path, symbol: str, kind: str, day: dt.date, interval: str = "1m") -> Path:
    name = f"aggTrades-{day}.csv.gz" if kind == "aggTrades" else f"klines-{interval}-{day}.csv.gz"
    return root / sym_id(symbol) / name


def _write(path: Path, header: list[str], rows) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with gzip.open(path, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow(r)
            n += 1
    return n


def parse_vision_aggtrades(text: str):
    for line in csv.reader(io.StringIO(text)):
        if not line or not line[0].isdigit():
            continue  # cabeçalho opcional
        # agg_id, price, qty, first_id, last_id, time, is_buyer_maker, best_match
        yield [norm_ts(line[5]), line[1], line[2], line[6].strip().lower() == "true"]


def parse_vision_klines(text: str):
    for line in csv.reader(io.StringIO(text)):
        if not line or not line[0].isdigit():
            continue
        yield [norm_ts(line[0]), line[1], line[2], line[3], line[4], line[5]]


def download_vision(client: httpx.Client, symbol: str, kind: str, day: dt.date,
                    root: Path, interval: str = "1m") -> int:
    s = sym_id(symbol)
    if kind == "aggTrades":
        url = f"{VISION}/aggTrades/{s}/{s}-aggTrades-{day}.zip"
    else:
        url = f"{VISION}/klines/{s}/{interval}/{s}-{interval}-{day}.zip"
    r = client.get(url)
    r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        text = z.read(z.namelist()[0]).decode()
    if kind == "aggTrades":
        return _write(out_path(root, symbol, kind, day),
                      ["ts_ms", "price", "qty", "is_buyer_maker"],
                      parse_vision_aggtrades(text))
    return _write(out_path(root, symbol, kind, day, interval),
                  ["ts_ms", "open", "high", "low", "close", "volume"],
                  parse_vision_klines(text))


def download_rest_klines(client: httpx.Client, symbol: str, day: dt.date,
                         root: Path, interval: str = "1m") -> int:
    step = INTERVAL_MS[interval]
    start = int(dt.datetime.combine(day, dt.time(), dt.timezone.utc).timestamp() * 1000)
    end = start + 86_400_000
    rows, cur = [], start
    while cur < end:
        r = client.get(f"{REST}/klines", params={
            "symbol": sym_id(symbol), "interval": interval,
            "startTime": cur, "endTime": end - 1, "limit": 1000})
        r.raise_for_status()
        batch = r.json()
        if not batch:
            break
        rows += [[norm_ts(k[0]), k[1], k[2], k[3], k[4], k[5]] for k in batch]
        cur = int(batch[-1][0]) + step
    return _write(out_path(root, symbol, "klines", day, interval),
                  ["ts_ms", "open", "high", "low", "close", "volume"], rows)


def download_rest_aggtrades(client: httpx.Client, symbol: str, day: dt.date,
                            root: Path, max_rows: int = 200_000) -> int:
    start = int(dt.datetime.combine(day, dt.time(), dt.timezone.utc).timestamp() * 1000)
    end = start + 86_400_000
    rows, cur = [], start
    while cur < end and len(rows) < max_rows:
        r = client.get(f"{REST}/aggTrades", params={
            "symbol": sym_id(symbol), "startTime": cur,
            "endTime": min(cur + 3_600_000, end) - 1, "limit": 1000})
        r.raise_for_status()
        batch = r.json()
        if not batch:
            cur += 3_600_000
            continue
        rows += [[norm_ts(t["T"]), t["p"], t["q"], bool(t["m"])] for t in batch]
        cur = int(batch[-1]["T"]) + 1
    return _write(out_path(root, symbol, "aggTrades", day),
                  ["ts_ms", "price", "qty", "is_buyer_maker"], rows)


def ensure_data(symbols: list[str], days: int, kind: str = "klines",
                interval: str = "1s", out: str | Path = "data/replay",
                force: bool = False, log=print) -> Path:
    """Garante os últimos `days` dias completos (até ontem, UTC) em disco.
    Pula arquivos já baixados (a menos que force=True)."""
    root = Path(out)
    today = dt.datetime.now(dt.timezone.utc).date()
    dates = [today - dt.timedelta(days=i) for i in range(days, 0, -1)]
    with httpx.Client(timeout=60, follow_redirects=True) as c:
        for sym in symbols:
            for d in dates:
                path = out_path(root, sym, kind, d, interval)
                if path.exists() and not force:
                    continue
                try:
                    n = download_vision(c, sym, kind, d, root, interval)
                    src = "vision"
                except Exception as e:  # dump do dia pode ainda não existir
                    log(f"  {sym} {d}: data.binance.vision falhou ({e.__class__.__name__}); usando REST")
                    n = (download_rest_aggtrades(c, sym, d, root) if kind == "aggTrades"
                         else download_rest_klines(c, sym, d, root, interval))
                    src = "rest"
                label = kind if kind == "aggTrades" else f"klines {interval}"
                log(f"{sym} {d} {label}: {n} linhas ({src})")
    return root


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--symbols", default="BTC/USDT,ETH/USDT,SOL/USDT,SUI/USDT")
    ap.add_argument("--days", type=int, default=1, help="dias completos até ontem (UTC)")
    ap.add_argument("--kind", choices=["aggTrades", "klines"], default="aggTrades")
    ap.add_argument("--interval", default="1m", choices=sorted(INTERVAL_MS))
    ap.add_argument("--out", default="data/replay")
    ap.add_argument("--force", action="store_true", help="rebaixa arquivos existentes")
    a = ap.parse_args(argv)
    ensure_data([s.strip() for s in a.symbols.split(",") if s.strip()],
                a.days, a.kind, a.interval, a.out, a.force)


if __name__ == "__main__":
    main()
