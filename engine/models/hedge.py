"""Hedge dinâmico: pronto, porém DESLIGADO por padrão (``HEDGE_ENABLED=false``).

Ideia: neutralizar o beta do inventário alt (ETH/SOL/SUI) contra BTC usando um
instrumento de hedge (ex.: perpétuo). Como o projeto opera apenas Spot sem
alavancagem, o módulo só calcula a intenção e nunca emite ordem enquanto
desligado. Beta estimado por EWMA de cov/var dos log-retornos.

    beta_i  = cov(r_i, r_btc) / var(r_btc)
    hedge   = -Σ_i beta_i * exposure_i   (em USDT de BTC)
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field


def _env_bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(slots=True)
class HedgeConfig:
    enabled: bool = field(default_factory=lambda: _env_bool("HEDGE_ENABLED", False))
    anchor: str = "BTC/USDT"
    ewma_lambda: float = 0.995
    min_hedge_notional: float = 10.0
    rebalance_band: float = 0.25  # só rebalanceia se |alvo - atual| > 25% do alvo


@dataclass(slots=True)
class HedgeIntent:
    enabled: bool
    target_notional: float  # negativo = vender anchor
    betas: dict[str, float]
    action: str  # "NONE" | "REBALANCE" | "DISABLED"
    reason: str


class BetaEstimator:
    def __init__(self, lam: float = 0.995):
        self.lam = lam
        self.cov = 0.0
        self.var = 1e-12
        self.last: dict[str, float] = {}

    def update(self, r_asset: float, r_anchor: float) -> float:
        lam = self.lam
        self.cov = lam * self.cov + (1 - lam) * r_asset * r_anchor
        self.var = lam * self.var + (1 - lam) * r_anchor * r_anchor
        return self.beta

    @property
    def beta(self) -> float:
        return self.cov / self.var if self.var > 1e-15 else 0.0


class DynamicHedger:
    def __init__(self, cfg: HedgeConfig | None = None):
        self.cfg = cfg or HedgeConfig()
        self.est: dict[str, BetaEstimator] = {}
        self._last_px: dict[str, float] = {}
        self.current_hedge = 0.0

    def on_prices(self, prices: dict[str, float]) -> None:
        a = self.cfg.anchor
        if a not in prices:
            return
        prev_a = self._last_px.get(a)
        if prev_a:
            ra = math.log(prices[a] / prev_a)
            for s, px in prices.items():
                if s == a or s not in self._last_px:
                    continue
                ri = math.log(px / self._last_px[s])
                self.est.setdefault(s, BetaEstimator(self.cfg.ewma_lambda)).update(ri, ra)
        self._last_px.update(prices)

    def intent(self, exposures: dict[str, float]) -> HedgeIntent:
        betas = {s: e.beta for s, e in self.est.items()}
        target = -sum(betas.get(s, 1.0 if s == self.cfg.anchor else 0.0) * x for s, x in exposures.items())
        if not self.cfg.enabled:
            return HedgeIntent(False, target, betas, "DISABLED", "HEDGE_ENABLED=false (spot sem alavancagem)")
        diff = target - self.current_hedge
        if abs(diff) < self.cfg.min_hedge_notional or abs(diff) < self.cfg.rebalance_band * abs(target):
            return HedgeIntent(True, target, betas, "NONE", f"dentro da banda (Δ={diff:.2f})")
        return HedgeIntent(True, target, betas, "REBALANCE", f"rebalancear Δ={diff:.2f} USDT")
