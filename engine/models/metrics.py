"""Métricas de performance para o dashboard (Wallet / PnL + Payoff Bowtie)."""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field


@dataclass(slots=True)
class ClosedTrade:
    symbol: str
    entry_ts: float
    exit_ts: float
    entry_price: float
    exit_price: float
    qty: float
    pnl: float  # USDT líquido de taxas
    entry_edge_bps: float = 0.0

    @property
    def ret_bps(self) -> float:
        cost = self.entry_price * self.qty
        return self.pnl / cost * 1e4 if cost else 0.0

    @property
    def underlying_bps(self) -> float:
        return (self.exit_price / self.entry_price - 1) * 1e4


@dataclass
class PerformanceTracker:
    start_ts: float | None = None
    trades: list[ClosedTrade] = field(default_factory=list)
    n_fills: int = 0
    last_ts: float | None = None

    def on_fill(self, ts: float) -> None:
        self.n_fills += 1
        if self.start_ts is None:
            self.start_ts = ts
        self.last_ts = ts

    def on_close(self, t: ClosedTrade) -> None:
        self.trades.append(t)

    def mark(self, ts: float) -> None:
        if self.start_ts is None:
            self.start_ts = ts
        self.last_ts = ts

    def summary(self) -> dict:
        pnls = [t.pnl for t in self.trades]
        n = len(pnls)
        hours = max(((self.last_ts or 0) - (self.start_ts or 0)) / 3600.0, 1e-9)
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p <= 0]
        return {
            "trades": n,
            "fills": self.n_fills,
            "pnl_total": sum(pnls),
            "pnl_mean": statistics.fmean(pnls) if n else 0.0,
            "pnl_median": statistics.median(pnls) if n else 0.0,
            "win_rate_pct": 100.0 * len(wins) / n if n else 0.0,
            "trades_per_hour": n / hours if self.start_ts is not None else 0.0,
            "avg_win": statistics.fmean(wins) if wins else 0.0,
            "avg_loss": statistics.fmean(losses) if losses else 0.0,
            "profit_factor": (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else None,
        }


def payoff_bowtie(trades: list[ClosedTrade], n_bins: int = 11) -> dict:
    """Payoff Bowtie: retorno do trade (bps, líquido) vs. movimento do
    subjacente durante a posição (bps), separado por regime de exposição.

    Lado esquerdo (subjacente caiu) mostra a perda absorvida pela exposição
    comprada; lado direito, o ganho capturado. A assimetria entre as asas é o
    que o gráfico quer evidenciar. Retorna pontos crus + bandas p10/p50/p90 por bin.
    """
    pts = [{"x": t.underlying_bps, "y": t.ret_bps, "symbol": t.symbol, "side": "LONG"} for t in trades]
    if not pts:
        return {"points": [], "bins": [], "asymmetry": None}
    xs = [p["x"] for p in pts]
    lo, hi = min(xs), max(xs)
    if hi - lo < 1e-9:
        hi = lo + 1.0
    w = (hi - lo) / n_bins
    bins = []
    for i in range(n_bins):
        a, b = lo + i * w, lo + (i + 1) * w
        ys = sorted(p["y"] for p in pts if a <= p["x"] < b or (i == n_bins - 1 and p["x"] == hi))
        if not ys:
            continue
        q = lambda f: ys[min(len(ys) - 1, int(f * (len(ys) - 1) + 0.5))]  # noqa: E731
        bins.append({"x_mid": 0.5 * (a + b), "n": len(ys), "p10": q(0.1), "p50": q(0.5), "p90": q(0.9)})
    up = [p["y"] for p in pts if p["x"] > 0]
    dn = [p["y"] for p in pts if p["x"] <= 0]
    asym = (statistics.fmean(up) if up else 0.0) + (statistics.fmean(dn) if dn else 0.0)
    return {"points": pts, "bins": bins, "asymmetry": asym}
