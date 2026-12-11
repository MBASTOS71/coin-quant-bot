"""Estimador de preço justo: Filtro de Kalman local-level / local-linear-trend.

Observação ``y_t`` = log(microprice), onde o microprice pondera o mid pelo
desbalanço do livro L2 (ver :func:`microprice`). Trabalhar em log deixa Q e R em
unidades de retorno, então os mesmos parâmetros servem para BTC e SUI.

Modelo (``trend=True``)::

    x_t = [level_t, slope_t]
    x_t = F x_{t-1} + w_t,   F = [[1, dt], [0, 1]],  w ~ N(0, Q dt)
    y_t = H x_t + v_t,       H = [1, 0],             v ~ N(0, R_t)

``R_t`` é adaptativo: piso + (meio spread relativo)^2, porque o microprice é
mais ruidoso quando o spread abre. ``Q`` pode ser ajustado online pelas
inovações (``adaptive_q``), o que mantém as inovações padronizadas ~N(0,1).

Saídas por passo (:class:`KalmanEstimate`, convertível em ``schemas.KalmanState``): fair (em preço), fair previsto em
``horizon_s``, inovação bruta e padronizada, ganho de Kalman do nível e
variância. :meth:`KalmanFilter.acf` devolve a autocorrelação das inovações
(diagnóstico: um modelo bem especificado tem ACF ≈ 0 em todos os lags).
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

import numpy as np

from engine.schemas import KalmanState as KalmanStateSchema

from .types import BookSnapshot, ms_to_s


def microprice(book: BookSnapshot, levels: int = 5, decay: float = 0.5) -> float:
    """Microprice ponderado pelo desbalanço de profundidade nos ``levels`` níveis.

    I = Vb / (Vb + Va), com volumes ponderados por ``decay**k`` no nível k.
    microprice = I * ask + (1 - I) * bid  (pressão compradora puxa para o ask).
    """
    vb = 0.0
    va = 0.0
    w = 1.0
    for k in range(min(levels, len(book.bids), len(book.asks))):
        vb += w * book.bids[k].qty
        va += w * book.asks[k].qty
        w *= decay
    tot = vb + va
    if tot <= 0:
        return book.mid
    imb = vb / tot
    return imb * book.best_ask + (1.0 - imb) * book.best_bid


def book_imbalance(book: BookSnapshot, levels: int = 5, decay: float = 0.5) -> float:
    """Desbalanço em [-1, 1]: +1 = só bids, -1 = só asks."""
    vb = va = 0.0
    w = 1.0
    for k in range(min(levels, len(book.bids), len(book.asks))):
        vb += w * book.bids[k].qty
        va += w * book.asks[k].qty
        w *= decay
    tot = vb + va
    return 0.0 if tot <= 0 else (vb - va) / tot


@dataclass(slots=True)
class KalmanConfig:
    trend: bool = True
    q_level: float = 1e-9  # variância do nível por segundo (log-retorno^2/s)
    q_slope: float = 1e-14  # variância do slope por segundo
    r_floor: float = 1e-10  # piso do ruído de observação
    spread_r_mult: float = 0.25  # R += mult * (meio-spread relativo)^2
    adaptive_q: bool = True
    adapt_alpha: float = 0.01  # EWMA do quadrado da inovação padronizada
    horizon_s: float = 120.0  # horizonte da previsão usada como "fair" de decisão
    max_forecast_bps: float = 150.0  # limita a extrapolação da tendência
    acf_window: int = 500
    max_dt: float = 60.0  # limita dt após gaps (reconexão de WS)


@dataclass(slots=True)
class KalmanEstimate:
    ts: float  # segundos
    observed: float  # microprice observado
    fair: float  # nível filtrado (preço)
    fair_forecast: float  # previsão em horizon_s (preço)
    slope_bps_s: float  # tendência em bps/s
    innovation: float  # y - y_pred (log)
    std_innovation: float  # inovação / sqrt(S)
    gain: float  # ganho de Kalman do nível
    fair_std_bps: float  # desvio-padrão do nível em bps
    q_scale: float
    variance: float = 0.0  # P[0,0] (log-preço^2)

    def to_schema(self, symbol: str) -> KalmanStateSchema:
        return KalmanStateSchema(
            symbol=symbol,
            ts=int(self.ts * 1000),
            observed=self.observed,
            fair=self.fair,
            variance=self.variance,
            gain=self.gain,
            innovation=self.innovation,
            innovation_std=self.std_innovation,
            trend=self.slope_bps_s,
        )


class KalmanFilter:
    def __init__(self, cfg: KalmanConfig | None = None):
        self.cfg = cfg or KalmanConfig()
        n = 2 if self.cfg.trend else 1
        self.n = n
        self.x: np.ndarray | None = None
        self.P = np.eye(n)
        self.last_ts: float | None = None
        self.q_scale = 1.0
        self._ewma_z2 = 1.0
        self._innov: deque[float] = deque(maxlen=self.cfg.acf_window)
        self.state: KalmanEstimate | None = None
        self.n_updates = 0

    # ------------------------------------------------------------------
    def update_book(self, book: BookSnapshot) -> KalmanEstimate:
        mp = microprice(book)
        half_spread_rel = 0.5 * (book.best_ask - book.best_bid) / book.mid
        return self.update(ms_to_s(book.ts), mp, half_spread_rel)

    def update(self, ts: float, price: float, half_spread_rel: float = 0.0) -> KalmanEstimate:
        cfg = self.cfg
        y = math.log(price)
        R = cfg.r_floor + cfg.spread_r_mult * half_spread_rel * half_spread_rel

        if self.x is None:
            self.x = np.zeros(self.n)
            self.x[0] = y
            self.P = np.eye(self.n) * 1e-6
            if self.n == 2:
                self.P[1, 1] = 1e-10
            self.last_ts = ts
            self.state = KalmanEstimate(ts, price, price, price, 0.0, 0.0, 0.0, 1.0, 0.0, 1.0)
            return self.state

        dt = min(max(ts - (self.last_ts or ts), 1e-3), cfg.max_dt)
        self.last_ts = ts

        # --- predição
        if self.n == 2:
            F = np.array([[1.0, dt], [0.0, 1.0]])
            Q = self.q_scale * np.array(
                [
                    [cfg.q_level * dt + cfg.q_slope * dt**3 / 3, cfg.q_slope * dt**2 / 2],
                    [cfg.q_slope * dt**2 / 2, cfg.q_slope * dt],
                ]
            )
        else:
            F = np.array([[1.0]])
            Q = np.array([[self.q_scale * cfg.q_level * dt]])
        x_pred = F @ self.x
        P_pred = F @ self.P @ F.T + Q

        # --- atualização (H = [1, 0])
        S = P_pred[0, 0] + R
        innov = y - x_pred[0]
        K = P_pred[:, 0] / S
        self.x = x_pred + K * innov
        # forma de Joseph simplificada para H = e1 (estável numericamente)
        KH = np.zeros((self.n, self.n))
        KH[:, 0] = K
        I_KH = np.eye(self.n) - KH
        self.P = I_KH @ P_pred @ I_KH.T + np.outer(K, K) * R

        z = innov / math.sqrt(S)
        if cfg.adaptive_q:
            # se z^2 médio > 1 o modelo está lento demais -> aumenta Q
            self._ewma_z2 = (1 - cfg.adapt_alpha) * self._ewma_z2 + cfg.adapt_alpha * z * z
            self.q_scale = float(np.clip(self.q_scale * self._ewma_z2 ** cfg.adapt_alpha, 1e-3, 1e4))

        self._innov.append(z)
        self.n_updates += 1

        level = self.x[0]
        slope = self.x[1] if self.n == 2 else 0.0
        fair = math.exp(level)
        self.state = KalmanEstimate(
            ts=ts,
            observed=price,
            fair=fair,
            fair_forecast=math.exp(
                level + max(-cfg.max_forecast_bps, min(cfg.max_forecast_bps, slope * cfg.horizon_s * 1e4)) / 1e4
            ),
            slope_bps_s=slope * 1e4,
            innovation=innov,
            std_innovation=z,
            gain=float(K[0]),
            fair_std_bps=math.sqrt(max(self.P[0, 0], 0.0)) * 1e4,
            q_scale=self.q_scale,
            variance=float(self.P[0, 0]),
        )
        return self.state

    # ------------------------------------------------------------------
    def acf(self, max_lag: int = 20) -> list[float]:
        """ACF das inovações padronizadas, lags 1..max_lag."""
        z = np.asarray(self._innov, dtype=float)
        return autocorr(z, max_lag)

    def warmed_up(self, min_updates: int = 50) -> bool:
        return self.n_updates >= min_updates


def autocorr(x: np.ndarray, max_lag: int) -> list[float]:
    n = len(x)
    if n < 3:
        return [0.0] * max_lag
    x = x - x.mean()
    denom = float(x @ x)
    if denom <= 0:
        return [0.0] * max_lag
    out = []
    for lag in range(1, max_lag + 1):
        out.append(float(x[:-lag] @ x[lag:]) / denom if lag < n else 0.0)
    return out
