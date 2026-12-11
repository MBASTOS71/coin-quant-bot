"""Configuração central lida do ambiente (.env). Sem segredos em código."""
from __future__ import annotations

from functools import lru_cache
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # ---- Modo / travas ----------------------------------------------------
    dry_run: bool = True
    live_trading: bool = False
    live_confirm_token: str = ""          # precisa ser igual a LIVE_CONFIRM_PHRASE
    kill_resume_token: str = "change-me"

    # ---- Mercado ----------------------------------------------------------
    exchange: str = "binance"
    market_type: str = "spot"
    symbols: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["BTC/USDT", "ETH/USDT", "SOL/USDT", "SUI/USDT"]
    )
    data_source: str = "live"             # live | replay | synthetic
    replay_path: str = "data/replay"
    state_path: str = ""                  # salva/restaura a simulação PAPER (vazio = desligado)
    state_save_s: float = 60.0
    replay_speed: float = 10.0            # 1.0 = tempo real; 0 = máximo

    # ---- Capital / risco --------------------------------------------------
    paper_starting_capital: float = 100.0
    compounding: bool = True
    max_position_pct: float = 0.20
    max_daily_loss_pct: float = 0.03
    max_slippage_bps: float = 10.0
    edge_cost_multiplier: float = 2.0
    min_notional_usd: float = 10.0
    taker_fee_bps: float = 10.0           # Binance spot padrão 0,10%
    maker_fee_bps: float = 10.0
    hedge_enabled: bool = False

    # ---- Filtro de horário (UTC) -----------------------------------------
    session_filter_enabled: bool = False
    session_hours_utc: str = "07-11,13-17"  # Londres + NY

    # ---- Infra ------------------------------------------------------------
    redis_url: str = "redis://redis:6379/0"
    database_url: str = "postgresql://coin:coin@timescale:5432/coin"
    ws_max_hz: float = 10.0
    binance_api_key: str = ""
    binance_api_secret: str = ""

    LIVE_CONFIRM_PHRASE: str = "I_UNDERSTAND_REAL_MONEY_RISK"

    @field_validator("symbols", mode="before")
    @classmethod
    def _split_symbols(cls, v):
        if isinstance(v, str):
            return [s.strip().upper() for s in v.split(",") if s.strip()]
        return v

    @model_validator(mode="after")
    def _guard_live(self):
        # Travas: LIVE só com DRY_RUN=false + LIVE_TRADING=true + token exato.
        if self.live_trading and not self.dry_run:
            if self.live_confirm_token != self.LIVE_CONFIRM_PHRASE:
                raise ValueError(
                    "LIVE_TRADING exige LIVE_CONFIRM_TOKEN correto. Abortando."
                )
            if not (self.binance_api_key and self.binance_api_secret):
                raise ValueError("LIVE_TRADING exige chaves da Binance.")
        if not 0 < self.max_position_pct <= 1:
            raise ValueError("MAX_POSITION_PCT deve estar em (0, 1].")
        if self.edge_cost_multiplier < 1:
            raise ValueError("EDGE_COST_MULTIPLIER < 1 aceita trades com edge negativo.")
        return self

    @property
    def is_live(self) -> bool:
        return self.live_trading and not self.dry_run

    @property
    def mode(self) -> str:
        return "LIVE" if self.is_live else "PAPER"

    def session_windows(self) -> list[tuple[int, int]]:
        out = []
        for part in self.session_hours_utc.split(","):
            a, b = part.split("-")
            out.append((int(a), int(b)))
        return out

    def public_dict(self) -> dict:
        d = self.model_dump(exclude={"binance_api_key", "binance_api_secret",
                                     "live_confirm_token", "kill_resume_token",
                                     "LIVE_CONFIRM_PHRASE", "database_url"})
        d["mode"] = self.mode
        return d


@lru_cache
def get_settings() -> Settings:
    return Settings()
