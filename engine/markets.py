"""Perfis de mercado além da Binance: ações/ETFs dos EUA (Alpaca) e câmbio (OANDA).

O motor (Kalman, Edge, risco, paper broker) é o mesmo; aqui ficam só as
diferenças de cada mercado:

- símbolos no formato do motor ``BASE/USD`` (o motor contabiliza tudo em USD):
    ações:  ``AAPL/USD`` = ação AAPL cotada em dólar
    câmbio: ``EUR/USD`` direto; pares com o dólar na frente (USD/JPY, USD/CHF,
            USD/CAD) entram invertidos como ``JPY/USD``, ``CHF/USD``, ``CAD/USD``
            para a carteira continuar em dólar (comprar JPY/USD = vender USD/JPY).
- filtros de ordem (tick, passo de quantidade, mínimo em USD);
- spread e profundidade típicos, usados só pelo backtest (livro sintético).

EXCHANGE no .env escolhe o perfil: ``binance`` (padrão), ``alpaca``, ``kraken_fx``
(câmbio sem cadastro) ou ``oanda`` (câmbio com conta demo; indisponível no Brasil).
"""
from __future__ import annotations

import datetime as dt

from engine.connectors.exchange_info import SymbolFilters

STOCK_SYMBOLS = ("SPY/USD", "QQQ/USD", "AAPL/USD", "NVDA/USD", "MSFT/USD",
                 "AMZN/USD", "META/USD", "GOOGL/USD", "TSLA/USD", "AMD/USD")
# câmbio com livro real e grátis na Kraken (sem cadastro); a OANDA aceita também NZD e JPY
FX_SYMBOLS = ("EUR/USD", "GBP/USD", "AUD/USD", "CAD/USD", "CHF/USD", "XAU/USD")

# Pares em que o dólar é a moeda base na OANDA: o motor recebe o inverso.
METALS = {"XAU", "XAG"}
FX_INVERTED = {"JPY", "CHF", "CAD", "MXN", "BRL", "SEK", "NOK", "ZAR", "SGD", "HKD", "CNH"}

# Spread típico (bps) e profundidade por nível (USD) — só para o backtest.
# Ações: o feed grátis (IEX) mostra um spread maior que o consolidado; os
# valores abaixo já são pessimistas (~2x o NBBO típico no pregão regular).
# Câmbio: spread médio da conta padrão OANDA (sem comissão) no horário líquido.
SPREAD_PROFILES: dict[str, tuple[float, float]] = {
    "SPY/USD": (0.4, 400_000.0),
    "QQQ/USD": (0.6, 250_000.0),
    "AAPL/USD": (1.0, 120_000.0),
    "NVDA/USD": (1.2, 150_000.0),
    "MSFT/USD": (1.0, 100_000.0),
    "AMZN/USD": (1.2, 100_000.0),
    "META/USD": (1.6, 60_000.0),
    "GOOGL/USD": (1.2, 80_000.0),
    "TSLA/USD": (1.0, 120_000.0),
    "AMD/USD": (2.0, 60_000.0),
    "EUR/USD": (1.2, 1_000_000.0),
    "GBP/USD": (1.6, 1_000_000.0),
    "AUD/USD": (2.0, 1_000_000.0),
    "NZD/USD": (3.0, 500_000.0),
    "JPY/USD": (1.4, 1_000_000.0),
    "CHF/USD": (2.0, 500_000.0),
    "CAD/USD": (2.0, 500_000.0),
    "XAU/USD": (1.0, 200_000.0),   # ouro (onça troy)
}


def market_of(exchange: str) -> str:
    e = (exchange or "binance").lower()
    if e in ("alpaca", "stocks", "acoes"):
        return "alpaca"
    if e == "oanda":
        return "oanda"
    if e in ("kraken", "kraken_fx", "fx", "forex", "cambio"):
        return "kraken_fx"
    return "binance"


def base_of(symbol: str) -> str:
    return symbol.split("/")[0].upper()


# ----------------------------------------------------------------- filtros
def stock_filters(symbols) -> dict[str, SymbolFilters]:
    """Alpaca aceita ação fracionada a partir de US$ 1 (até 9 casas)."""
    return {s: SymbolFilters(s, tick_size=0.0001, step_size=0.000001,
                             min_qty=0.000001, min_notional=1.0) for s in symbols}


def fx_filters(symbols) -> dict[str, SymbolFilters]:
    """OANDA negocia a partir de 1 unidade da moeda; preço livre (5 casas)."""
    out = {}
    for s in symbols:
        step = 0.0001 if base_of(s) in METALS else 1.0  # ouro em fração de onça
        out[s] = SymbolFilters(s, tick_size=0.0, step_size=step, min_qty=step, min_notional=1.0)
    return out


def load_market_filters(settings) -> dict[str, SymbolFilters]:
    m = market_of(settings.exchange)
    if m == "alpaca":
        return stock_filters(settings.symbols)
    if m in ("oanda", "kraken_fx"):
        return fx_filters(settings.symbols)
    from engine.connectors.exchange_info import load_filters
    return load_filters(settings.symbols)


# ------------------------------------------------------------ símbolos OANDA
def oanda_instrument(symbol: str) -> tuple[str, bool]:
    """``EUR/USD`` -> (``EUR_USD``, False); ``JPY/USD`` -> (``USD_JPY``, True)."""
    base, quote = symbol.upper().split("/")
    if quote == "USD" and base in FX_INVERTED:
        return f"USD_{base}", True
    return f"{base}_{quote}", False


# --------------------------------------------------------- horário de pregão
def _nth_sunday(year: int, month: int, n: int) -> dt.date:
    d = dt.date(year, month, 1)
    d += dt.timedelta(days=(6 - d.weekday()) % 7)
    return d + dt.timedelta(weeks=n - 1)


def ny_offset_hours(ts_utc: dt.datetime) -> int:
    """Fuso de Nova York sem depender de tzdata: -4 no horário de verão, -5 fora."""
    y = ts_utc.year
    start = dt.datetime.combine(_nth_sunday(y, 3, 2), dt.time(7), dt.timezone.utc)   # 2h EST
    end = dt.datetime.combine(_nth_sunday(y, 11, 1), dt.time(6), dt.timezone.utc)    # 2h EDT
    return -4 if start <= ts_utc < end else -5


def us_regular_session(ts_ms: int) -> bool:
    """Pregão regular NYSE/Nasdaq: seg-sex, 9h30-16h de Nova York.
    Feriados não são listados: neles simplesmente não chegam cotações."""
    utc = dt.datetime.fromtimestamp(ts_ms / 1000, dt.timezone.utc)
    ny = utc + dt.timedelta(hours=ny_offset_hours(utc))
    if ny.weekday() >= 5:
        return False
    minutes = ny.hour * 60 + ny.minute
    return 9 * 60 + 30 <= minutes < 16 * 60
