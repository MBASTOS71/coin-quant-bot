"""Contrato compartilhado entre engine, backend e frontend.

Todas as threads (conectores, motor quant, execução/risco, dashboard) importam
daqui. Mudanças são aditivas: não renomear nem remover campos sem combinar.

Convenções:
- Timestamps: `ts` em milissegundos UNIX (UTC), int.
- Símbolos: formato ccxt unificado, ex. "BTC/USDT".
- Preços/quantidades: float (dados de mercado). Valores em USDT: `*_usd`.
- bps: 1 bp = 0.01%. Edge e slippage sempre em bps.
"""
from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1.0.0"

Symbol = str  # "BTC/USDT"


class _Base(BaseModel):
    model_config = ConfigDict(frozen=False, extra="forbid", populate_by_name=True)


# --------------------------------------------------------------------------- #
# Enums
# --------------------------------------------------------------------------- #
class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    LIMIT_MAKER = "LIMIT_MAKER"  # post-only


class OrderStatus(str, Enum):
    NEW = "NEW"
    QUEUED = "QUEUED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"


class TradeMode(str, Enum):
    PAPER = "PAPER"
    LIVE = "LIVE"


class Action(str, Enum):
    """Decisão do motor para um tick."""

    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"
    HEDGE = "HEDGE"
    FLATTEN = "FLATTEN"
    BLOCKED = "BLOCKED"  # bloqueado por regra de risco


class FeedEventKind(str, Enum):
    """Tipos exibidos no feed Live Trades."""

    BUY = "BUY"
    SELL = "SELL"
    SETTLED = "SETTLED"
    HEDGED = "HEDGED"


# --------------------------------------------------------------------------- #
# Dados de mercado
# --------------------------------------------------------------------------- #
class PriceLevel(_Base):
    price: float
    qty: float


class OrderBookL2(_Base):
    """Snapshot do livro (top N níveis). bids desc, asks asc."""

    symbol: Symbol
    ts: int
    bids: list[PriceLevel]
    asks: list[PriceLevel]
    last_update_id: Optional[int] = None

    @property
    def best_bid(self) -> float:
        return self.bids[0].price

    @property
    def best_ask(self) -> float:
        return self.asks[0].price

    @property
    def mid(self) -> float:
        return 0.5 * (self.best_bid + self.best_ask)

    @property
    def microprice(self) -> float:
        """Mid ponderado pelo desbalanço do topo do livro."""
        b, a = self.bids[0], self.asks[0]
        tot = b.qty + a.qty
        if tot <= 0:
            return self.mid
        return (a.price * b.qty + b.price * a.qty) / tot

    @property
    def spread_bps(self) -> float:
        return (self.best_ask - self.best_bid) / self.mid * 1e4


class Trade(_Base):
    """Trade público do mercado (aggTrade)."""

    symbol: Symbol
    ts: int
    price: float
    qty: float
    side: Side  # lado agressor (taker)
    trade_id: Optional[int] = None


class Tick(_Base):
    """Resumo por símbolo emitido pelos conectores a cada atualização."""

    symbol: Symbol
    ts: int
    bid: float
    ask: float
    bid_qty: float
    ask_qty: float
    last: float
    mid: float
    microprice: float
    volume_24h: Optional[float] = None


# --------------------------------------------------------------------------- #
# Motor quantitativo
# --------------------------------------------------------------------------- #
class KalmanState(_Base):
    symbol: Symbol
    ts: int
    observed: float          # z_t (microprice)
    fair: float              # x̂_t|t
    variance: float          # P_t|t
    gain: float              # K_t
    innovation: float        # y_t = z_t - x̂_t|t-1
    innovation_std: float    # y_t / sqrt(S_t)
    trend: Optional[float] = None  # modelo local-trend (opcional)


class Signal(_Base):
    symbol: Symbol
    ts: int
    fair_price: float
    best_bid: float
    best_ask: float
    edge_buy_bps: float      # (fair - ask)/ask * 1e4
    edge_sell_bps: float     # (bid - fair)/bid * 1e4
    cost_bps: float          # custo round-trip: 2*fee_taker + slippage esperado (entrada+saída)
    threshold_bps: float     # EDGE_COST_MULTIPLIER * cost_bps
    vwap: Optional[float] = None
    inventory_skew_bps: float = 0.0
    action: Action = Action.HOLD
    confidence: float = Field(0.0, ge=0.0, le=1.0)


# --------------------------------------------------------------------------- #
# Execução
# --------------------------------------------------------------------------- #
class Order(_Base):
    id: str
    client_id: Optional[str] = None
    symbol: Symbol
    ts: int
    side: Side
    type: OrderType
    qty: float
    price: Optional[float] = None       # None para MARKET
    notional_usd: float
    status: OrderStatus = OrderStatus.NEW
    mode: TradeMode = TradeMode.PAPER
    signal_ts: Optional[int] = None     # liga ao Signal que gerou
    reason: Optional[str] = None


class Fill(_Base):
    order_id: str
    symbol: Symbol
    ts: int
    side: Side
    price: float
    qty: float
    notional_usd: float
    fee_usd: float
    fee_asset: str = "USDT"
    slippage_bps: float = 0.0
    latency_ms: Optional[float] = None  # sinal -> fill
    is_maker: bool = False
    mode: TradeMode = TradeMode.PAPER
    kind: FeedEventKind = FeedEventKind.BUY
    realized_pnl_usd: Optional[float] = None  # preenchido em SELL que reduz posição


class Position(_Base):
    symbol: Symbol
    ts: int
    qty: float                 # >= 0 em spot (sem short)
    avg_price: float
    mark_price: float
    notional_usd: float
    unrealized_pnl_usd: float
    realized_pnl_usd: float
    exposure_pct: float        # notional / equity


class Portfolio(_Base):
    ts: int
    mode: TradeMode
    cash_usd: float
    equity_usd: float
    starting_equity_usd: float
    day_start_equity_usd: float
    realized_pnl_usd: float
    unrealized_pnl_usd: float
    positions: list[Position] = []
    matched_inventory_pct: float = 0.0     # % do inventário já casado (compra com venda)
    position_imbalance_pct: float = 0.0    # desequilíbrio líquido entre ativos
    trades_count: int = 0
    win_rate: float = 0.0
    avg_trade_pnl_usd: float = 0.0
    median_trade_pnl_usd: float = 0.0
    trades_per_hour: float = 0.0


# --------------------------------------------------------------------------- #
# Risco
# --------------------------------------------------------------------------- #
class RiskState(_Base):
    ts: int
    dry_run: bool
    mode: TradeMode
    kill_switch: bool                    # True = tudo parado
    kill_reason: Optional[str] = None
    daily_pnl_pct: float
    max_daily_loss_pct: float
    max_position_pct: float
    max_slippage_bps: float
    edge_cost_multiplier: float
    min_notional_usd: float
    hedge_enabled: bool
    session_filter_active: bool = False
    open_exposure_pct: dict[Symbol, float] = {}
    breaches: list[str] = []             # regras violadas no último ciclo


# --------------------------------------------------------------------------- #
# Decision Trace
# --------------------------------------------------------------------------- #
class RuleCheck(_Base):
    rule: str          # ex. "edge>=2x_cost", "max_position_pct", "min_notional"
    passed: bool
    value: Optional[float] = None
    limit: Optional[float] = None


class DecisionTraceEntry(_Base):
    id: str
    ts: int
    symbol: Symbol
    action: Action
    message: str                       # linha legível p/ o console do dashboard
    fair_price: Optional[float] = None
    best_bid: Optional[float] = None
    best_ask: Optional[float] = None
    edge_bps: Optional[float] = None
    threshold_bps: Optional[float] = None
    inventory_qty: Optional[float] = None
    checks: list[RuleCheck] = []
    order_id: Optional[str] = None


# --------------------------------------------------------------------------- #
# Envelope WS (ver docs/ws-protocol.md)
# --------------------------------------------------------------------------- #
WsTopic = Literal[
    "hello", "tick", "book", "trade", "kalman", "signal", "order", "fill",
    "portfolio", "risk", "trace", "heartbeat", "error",
    "analytics",  # aditivo: bowtie, ACF, VWAP, hedge (engine/strategy/continuous.py::analytics)
]


class WsEnvelope(_Base):
    v: str = SCHEMA_VERSION
    topic: WsTopic
    ts: int
    symbol: Optional[Symbol] = None
    data: dict
