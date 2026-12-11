"""Filtros de símbolo da Binance Spot (tickSize, stepSize, minNotional).

Usa valores padrão embutidos e, opcionalmente, atualiza via REST público
GET /api/v3/exchangeInfo (sem chave de API).
"""
from __future__ import annotations

import json
import logging
import math
import os
import urllib.parse
import urllib.request
from dataclasses import dataclass

log = logging.getLogger(__name__)

REST_URL = os.getenv("BINANCE_REST_URL", "https://api.binance.com")


@dataclass(frozen=True)
class SymbolFilters:
    symbol: str
    tick_size: float
    step_size: float
    min_qty: float
    min_notional: float

    def round_qty(self, qty: float) -> float:
        """Arredonda a quantidade PARA BAIXO no stepSize."""
        if self.step_size <= 0:
            return qty
        steps = math.floor(qty / self.step_size + 1e-9)
        return round(steps * self.step_size, _decimals(self.step_size))

    def round_price(self, price: float, side_up: bool = False) -> float:
        if self.tick_size <= 0:
            return price
        f = math.ceil if side_up else math.floor
        ticks = f(price / self.tick_size - (1e-9 if side_up else -1e-9))
        return round(ticks * self.tick_size, _decimals(self.tick_size))


def _decimals(step: float) -> int:
    s = f"{step:.12f}".rstrip("0")
    return len(s.split(".")[1]) if "." in s else 0


# Valores de referência (podem mudar; use load_filters() para atualizar).
DEFAULT_FILTERS: dict[str, SymbolFilters] = {
    "BTC/USDT": SymbolFilters("BTC/USDT", 0.01, 0.00001, 0.00001, 5.0),
    "ETH/USDT": SymbolFilters("ETH/USDT", 0.01, 0.0001, 0.0001, 5.0),
    "SOL/USDT": SymbolFilters("SOL/USDT", 0.01, 0.001, 0.001, 5.0),
    "SUI/USDT": SymbolFilters("SUI/USDT", 0.0001, 0.1, 0.1, 5.0),
}


def parse_exchange_info(payload: dict, symbols: list[str]) -> dict[str, SymbolFilters]:
    wanted = {s.replace("/", ""): s for s in symbols}
    out: dict[str, SymbolFilters] = {}
    for info in payload.get("symbols", []):
        sym = wanted.get(info.get("symbol"))
        if not sym:
            continue
        f = {x["filterType"]: x for x in info.get("filters", [])}
        price = f.get("PRICE_FILTER", {})
        lot = f.get("LOT_SIZE", {})
        notional = f.get("NOTIONAL") or f.get("MIN_NOTIONAL") or {}
        out[sym] = SymbolFilters(
            symbol=sym,
            tick_size=float(price.get("tickSize", 0)),
            step_size=float(lot.get("stepSize", 0)),
            min_qty=float(lot.get("minQty", 0)),
            min_notional=float(notional.get("minNotional", 0)),
        )
    return out


def load_filters(symbols: list[str], timeout: float = 5.0) -> dict[str, SymbolFilters]:
    """Busca filtros reais; em caso de falha, cai para DEFAULT_FILTERS."""
    result = {s: DEFAULT_FILTERS[s] for s in symbols if s in DEFAULT_FILTERS}
    try:
        q = json.dumps([s.replace("/", "") for s in symbols], separators=(",", ":"))
        url = f"{REST_URL}/api/v3/exchangeInfo?symbols={urllib.parse.quote(q)}"
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310
            result.update(parse_exchange_info(json.load(r), symbols))
    except Exception as e:  # rede indisponível etc.
        log.warning("exchangeInfo indisponível (%s); usando filtros padrão", e)
    return result

