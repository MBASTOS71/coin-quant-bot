"""RiskManager: ponto único de aprovação pré-trade.

Ordem das verificações (a primeira que falhar rejeita):
  1. kill_switch         kill switch global travado (bloqueia entradas; vendas
                        que reduzem posição seguem liberadas)
  2. max_daily_loss_pct  perda do dia UTC (aciona o kill switch se >= limite)
  3. book                livro válido e par com filtros conhecidos
  4. max_open_orders     limite de ordens abertas
  5. session_filter      filtro de horário (só para entradas)
  6. no_short            spot: venda <= posição
  7. max_position_pct    compounding + 20% do equity por posição
  8. min_notional        valor mínimo de ordem (10 USDT)
  9. liquidity           livro tem profundidade para a quantidade
 10. max_slippage_bps    slippage estimado <= máximo (ordens a mercado)
 11. edge>=Nx_cost       edge >= N x custo round-trip (só para entradas):
                        taxa entrada + taxa saída (taker) + slippage entrada + saída

Cada verificação vira um `RuleCheck` do contrato, para o Decision Trace.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from engine.config import Settings
from engine.connectors.exchange_info import SymbolFilters
from engine.connectors.orderbook import OrderBook
from engine.execution.portfolio import Portfolio
from engine.execution.types import WorkingOrder, now_ms
from engine.schemas import OrderType, RiskState, RuleCheck, Side, TradeMode

from .edge_gate import check_edge, round_trip_cost_bps
from .kill_switch import DailyLossTracker, KillSwitch
from .session_filter import SessionFilter
from .sizing import min_notional, size_buy
from .slippage_guard import estimate_sweep, protection_limit

MAX_OPEN_ORDERS = 8


@dataclass
class RiskDecision:
    approved: bool = False
    qty: float = 0.0
    limit_price: float | None = None   # proteção de slippage p/ a execução
    reason: str = ""
    checks: list[RuleCheck] = field(default_factory=list)
    slippage_bps: float = 0.0
    threshold_bps: float | None = None
    cost_bps: float | None = None

    def add(self, rule: str, ok: bool, detail: str = "",
            value: float | None = None, limit: float | None = None) -> bool:
        self.checks.append(RuleCheck(rule=rule, passed=ok, value=value, limit=limit))
        if not ok and not self.reason:
            self.reason = f"{rule}: {detail}" if detail else rule
        return ok


class RiskManager:
    def __init__(self, settings: Settings, filters: dict[str, SymbolFilters],
                 kill_switch: KillSwitch | None = None,
                 max_open_orders: int = MAX_OPEN_ORDERS) -> None:
        self.s = settings
        self.filters = filters
        self.kill_switch = kill_switch or KillSwitch()
        self.daily = DailyLossTracker(settings.max_daily_loss_pct)
        self.session = SessionFilter(settings.session_windows(),
                                     settings.session_filter_enabled)
        self.max_open_orders = max_open_orders
        self.last_breaches: list[str] = []
        self.daily_pnl_pct = 0.0

    def fee_bps(self, is_maker: bool) -> float:
        return self.s.maker_fee_bps if is_maker else self.s.taker_fee_bps

    def on_equity(self, equity: float, now: int | None = None) -> bool:
        """Chamar a cada tick/fill: aciona o kill switch sem esperar ordem."""
        self.daily_pnl_pct = self.daily.update(equity, now)
        if -self.daily_pnl_pct >= self.s.max_daily_loss_pct:
            self.kill_switch.trip(
                f"perda diária {-self.daily_pnl_pct:.2%} >= {self.s.max_daily_loss_pct:.2%}")
            return True
        return False

    def check(self, order: WorkingOrder, book: OrderBook, portfolio: Portfolio,
              open_orders: int = 0, now: int | None = None) -> RiskDecision:
        now = now_ms() if now is None else now
        s = self.s
        d = RiskDecision()
        try:
            return self._check(order, book, portfolio, open_orders, now, s, d)
        finally:
            self.last_breaches = [c.rule for c in d.checks if not c.passed]

    def _check(self, order, book, portfolio, open_orders, now, s, d) -> RiskDecision:
        is_entry = order.side == Side.BUY          # spot: só compra abre posição
        aggressive = order.type == OrderType.MARKET
        fee_bps = self.fee_bps(is_maker=not aggressive)  # taxa de entrada
        fee_rate = fee_bps / 1e4
        flt = self.filters.get(order.symbol)

        # Kill switch bloqueia ENTRADAS. Vendas só reduzem posição (spot, sem
        # short), então continuam liberadas: fechar nunca fica preso.
        if not d.add("kill_switch", not (is_entry and self.kill_switch.tripped),
                     self.kill_switch.reason):
            return d
        self.on_equity(portfolio.equity, now)
        if not d.add("max_daily_loss_pct", not (is_entry and self.kill_switch.tripped),
                     self.kill_switch.reason, value=-self.daily_pnl_pct,
                     limit=s.max_daily_loss_pct):
            return d
        if not d.add("book", book.is_valid() and flt is not None,
                     "livro inválido" if flt else "par sem filtros"):
            return d
        if not d.add("max_open_orders", open_orders < self.max_open_orders,
                     f"{open_orders}/{self.max_open_orders}",
                     value=open_orders, limit=self.max_open_orders):
            return d
        if is_entry and not d.add("session_filter", self.session.is_open(now),
                                  "fora da janela de liquidez"):
            return d

        if aggressive or order.price is None:
            ref = book.best_ask if order.side == Side.BUY else book.best_bid
        else:
            ref = order.price
        mn = min_notional(s, flt)

        if order.side == Side.SELL:
            held = portfolio.pos(order.symbol).qty
            qty = flt.round_qty(min(order.qty or held, held))
            if not d.add("no_short", qty > 0, f"posição {held}", value=qty, limit=held):
                return d
            if not d.add("min_notional", qty * ref >= mn,
                         f"{qty * ref:.2f} < {mn:.2f} USDT", value=qty * ref, limit=mn):
                return d
        else:
            req = order.qty * ref if order.qty else None
            sz = size_buy(ref, order.symbol, portfolio, s, flt, fee_rate, req)
            room_ok = sz.room_notional >= mn
            if not d.add("max_position_pct", room_ok, sz.reason,
                         value=portfolio.exposure(order.symbol), limit=sz.cap_notional):
                return d
            if not d.add("min_notional", sz.ok, sz.reason, value=sz.notional, limit=mn):
                return d
            qty = sz.qty

        if aggressive:
            est = estimate_sweep(book, order.side, qty)
            if not d.add("liquidity", est is not None and est.fully_filled,
                         "livro raso para a quantidade"):
                return d
            d.slippage_bps = est.slippage_bps
            if not d.add("max_slippage_bps", est.slippage_bps <= s.max_slippage_bps,
                         f"{est.slippage_bps:.2f} bps", value=est.slippage_bps,
                         limit=s.max_slippage_bps):
                return d
            d.limit_price = protection_limit(book.mid, order.side, s.max_slippage_bps)
        elif order.type == OrderType.LIMIT_MAKER and order.price is not None:
            crosses = (order.side == Side.BUY and order.price >= book.best_ask) or \
                      (order.side == Side.SELL and order.price <= book.best_bid)
            if not d.add("post_only", not crosses, "LIMIT_MAKER cruzaria o livro"):
                return d

        if is_entry:
            # saída estimada como taker varrendo o lado oposto com a mesma qty
            exit_est = estimate_sweep(book, Side.SELL, qty)
            exit_slip = exit_est.slippage_bps if exit_est else s.max_slippage_bps
            cost = round_trip_cost_bps(fee_bps, s.taker_fee_bps, d.slippage_bps, exit_slip)
            d.cost_bps = cost
            e = check_edge(order.expected_edge_bps, cost, s.edge_cost_multiplier)
            d.threshold_bps = e.required_bps
            if not d.add(f"edge>={s.edge_cost_multiplier:g}x_cost", e.passed,
                         f"edge {e.edge_bps:.1f} bps < exigido {e.required_bps:.1f} bps "
                         f"(custo {e.cost_bps:.1f})",
                         value=e.edge_bps, limit=e.required_bps):
                return d

        d.approved = True
        d.qty = qty
        return d

    # ------------------------------------------------------------ publicação
    def state(self, portfolio: Portfolio, ts: int | None = None) -> RiskState:
        eq = portfolio.equity
        return RiskState(
            ts=ts or now_ms(),
            dry_run=self.s.dry_run,
            mode=TradeMode.LIVE if self.s.is_live else TradeMode.PAPER,
            kill_switch=self.kill_switch.tripped,
            kill_reason=self.kill_switch.reason or None,
            daily_pnl_pct=self.daily_pnl_pct,
            max_daily_loss_pct=self.s.max_daily_loss_pct,
            max_position_pct=self.s.max_position_pct,
            max_slippage_bps=self.s.max_slippage_bps,
            edge_cost_multiplier=self.s.edge_cost_multiplier,
            min_notional_usd=self.s.min_notional_usd,
            hedge_enabled=self.s.hedge_enabled,
            session_filter_active=self.s.session_filter_enabled and not self.session.is_open(ts),
            open_exposure_pct={sym: portfolio.exposure(sym) / eq if eq > 0 else 0.0
                               for sym in portfolio.positions},
            breaches=list(self.last_breaches),
        )
