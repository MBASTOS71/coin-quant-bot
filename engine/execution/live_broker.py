"""Live broker BLOQUEADO.

Para sequer instanciar é preciso, ao mesmo tempo:
  1. DRY_RUN=false
  2. LIVE_TRADING=true
  3. LIVE_CONFIRM_TOKEN igual a Settings.LIVE_CONFIRM_PHRASE
  4. BINANCE_API_KEY e BINANCE_API_SECRET definidos
  5. kill switch não acionado

Mesmo com tudo isso, o envio de ordens reais NÃO está implementado nesta
versão (NotImplementedError). Implementar só depois do checklist de
segurança do README e de um período consistente em paper trading.
"""
from __future__ import annotations

from engine.config import Settings
from engine.risk.kill_switch import KillSwitch


class LiveTradingBlocked(RuntimeError):
    pass


def live_gate_failures(s: Settings, kill_switch: KillSwitch | None = None) -> list[str]:
    fails: list[str] = []
    if s.dry_run:
        fails.append("DRY_RUN=true")
    if not s.live_trading:
        fails.append("LIVE_TRADING!=true")
    if s.live_confirm_token != s.LIVE_CONFIRM_PHRASE:
        fails.append("LIVE_CONFIRM_TOKEN não confere")
    if not (s.binance_api_key and s.binance_api_secret):
        fails.append("chaves de API ausentes")
    if kill_switch is not None and kill_switch.tripped:
        fails.append("kill switch acionado")
    return fails


class LiveBroker:
    mode = "LIVE"

    def __init__(self, s: Settings, kill_switch: KillSwitch | None = None) -> None:
        fails = live_gate_failures(s, kill_switch)
        if fails:
            raise LiveTradingBlocked("execução real bloqueada: " + "; ".join(fails))
        self.s = s
        self.kill_switch = kill_switch
        self.open_orders: dict = {}

    def submit(self, *args, **kwargs):
        raise NotImplementedError(
            "envio de ordens reais não implementado nesta versão (somente paper)")

    def cancel_all(self):
        raise NotImplementedError


def make_broker(s: Settings, paper_factory, kill_switch: KillSwitch | None = None):
    """Devolve o paper broker, a menos que TODAS as travas liberem."""
    if live_gate_failures(s, kill_switch):
        return paper_factory()
    return LiveBroker(s, kill_switch)
