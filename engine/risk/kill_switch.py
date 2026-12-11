"""Kill switch global e rastreador de perda diária.

O kill switch é *travado*: uma vez acionado (manual, Redis `coin:kill` ou
perda diária), só volta com `resume(token)` usando KILL_RESUME_TOKEN.
A virada do dia UTC NÃO o rearma sozinha. Enquanto acionado, bloqueia
novas entradas e cancela ordens abertas; vendas que reduzem posição seguem
liberadas para que fechar nunca fique preso.
"""
from __future__ import annotations

import hmac
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone


def now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class KillSwitch:
    tripped: bool = False
    reason: str = ""
    tripped_at: int | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # o estado (acionado ou não) é salvo em disco; o lock é recriado ao restaurar
    def __getstate__(self) -> dict:
        d = dict(self.__dict__)
        d.pop("_lock", None)
        return d

    def __setstate__(self, d: dict) -> None:
        self.__dict__.update(d)
        self._lock = threading.Lock()

    def trip(self, reason: str) -> bool:
        """Aciona. Retorna True se este chamado foi o que acionou."""
        with self._lock:
            if self.tripped:
                return False
            self.tripped = True
            self.reason = reason
            self.tripped_at = now_ms()
            return True

    def resume(self, token: str, expected: str) -> None:
        if not expected or expected == "change-me":
            raise PermissionError("defina KILL_RESUME_TOKEN antes de liberar o kill switch")
        if not hmac.compare_digest(token or "", expected):
            raise PermissionError("KILL_RESUME_TOKEN inválido")
        with self._lock:
            self.tripped = False
            self.reason = ""
            self.tripped_at = None


def utc_day(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


@dataclass
class DailyLossTracker:
    """Perda do dia UTC medida contra o equity da abertura do dia."""

    max_daily_loss_pct: float
    day: str = ""
    start_equity: float = 0.0

    def update(self, equity: float, now: int | None = None) -> float:
        """Atualiza e devolve o PnL do dia em fração (negativo = perda)."""
        now = now_ms() if now is None else now
        d = utc_day(now)
        if d != self.day:
            self.day = d
            self.start_equity = equity
        if self.start_equity <= 0:
            return 0.0
        return (equity - self.start_equity) / self.start_equity

    def breached(self, equity: float, now: int | None = None) -> bool:
        return -self.update(equity, now) >= self.max_daily_loss_pct
