"""Estratégia de giro contínuo 24/7 (Binance Spot, long-only, sem alavancagem).

Fluxo por update de book de cada símbolo::

    OrderBookL2 -> microprice L2 -> Kalman (fair, fair_h) -> skew A-S -> Edge
                -> checagens de risco locais -> OrderIntent (BUY/SELL) ou HOLD/BLOCKED
                -> DecisionTrace (sempre, com motivo) + schemas.Signal (dashboard)

Entrada (BUY): edge_buy >= EDGE_COST_MULTIPLIER x custo, slippage estimado
<= MAX_SLIPPAGE_BPS, notional >= MIN_NOTIONAL_USD, posição <= MAX_POSITION_PCT
do equity, dentro do filtro de horário (se ligado), modelo aquecido e kill
switch diário não acionado.

Saída (SELL), na primeira que ocorrer:
  * kill switch diário (FLATTEN: liquida e bloqueia entradas até 00:00 UTC)
  * take-profit líquido de taxas  (``take_profit_bps``)
  * stop-loss líquido              (``stop_loss_bps``)
  * reversão do modelo: edge_sell >= multiplicador x custo de uma perna
  * tempo máximo na posição        (``max_hold_s``)

Compounding: cada entrada usa ``max_position_pct * equity`` atual, então o
lucro realizado aumenta o tamanho seguinte (e a perda reduz).

As checagens daqui são defesa em profundidade. O gerenciador de risco do
backend (kill switch global ``coin:kill``, limites, slippage guard) continua
sendo a trava final antes do paper broker. Este módulo nunca envia ordens.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Optional

from engine.schemas import Action, RuleCheck
from engine.schemas import Portfolio as PortfolioSchema
from engine.schemas import Position as PositionSchema
from engine.schemas import Signal as SignalSchema
from engine.schemas import TradeMode

from ..models.edge import EdgeConfig, EdgeResult, compute_edge
from ..models.hedge import DynamicHedger, HedgeConfig
from ..models.inventory import Portfolio, SkewConfig, inventory_skew_bps
from ..models.kalman import KalmanConfig, KalmanFilter, book_imbalance
from ..models.metrics import ClosedTrade, PerformanceTracker, payoff_bowtie
from ..models.types import BookSnapshot, OrderIntent, Side, ms_to_s
from ..models.vwap import FillVWAP, RollingVWAP
from ..trace.decision_trace import DecisionTrace

DEFAULT_SYMBOLS = ("BTC/USDT", "ETH/USDT", "SOL/USDT", "SUI/USDT")


@dataclass
class StrategyConfig:
    symbols: tuple[str, ...] = DEFAULT_SYMBOLS
    initial_capital: float = 100.0
    compounding: bool = True
    max_position_pct: float = 0.20
    max_daily_loss_pct: float = 0.03  # fração (0.03 = 3%), igual a engine/config.py
    liquidate_on_kill: bool = True
    take_profit_bps: float = 60.0
    stop_loss_bps: float = 80.0
    max_hold_s: float = 4 * 3600.0
    cooldown_s: float = 30.0
    warmup_updates: int = 200
    min_eval_interval_s: float = 0.25  # throttling por símbolo
    session_filter: bool = False
    session_hours_utc: tuple[tuple[int, int], ...] = ((7, 11), (13, 17))  # Londres / NY
    cash_buffer_pct: float = 0.005  # reserva para a taxa
    pending_timeout_s: float = 15.0  # libera o símbolo se o broker não responder
    edge: EdgeConfig = field(default_factory=EdgeConfig)
    kalman: KalmanConfig = field(default_factory=KalmanConfig)
    skew: SkewConfig = field(default_factory=SkewConfig)
    hedge: HedgeConfig = field(default_factory=HedgeConfig)

    @classmethod
    def from_settings(cls, s=None) -> "StrategyConfig":
        """Constrói a partir de ``engine.config.Settings`` (variáveis de ambiente)."""
        if s is None:
            from engine.config import get_settings

            s = get_settings()
        return cls(
            symbols=tuple(s.symbols),
            initial_capital=s.paper_starting_capital,
            compounding=s.compounding,
            max_position_pct=s.max_position_pct,
            max_daily_loss_pct=s.max_daily_loss_pct,
            take_profit_bps=s.take_profit_bps,
            stop_loss_bps=s.stop_loss_bps,
            session_filter=s.session_filter_enabled,
            session_hours_utc=tuple(s.session_windows()),
            edge=EdgeConfig(
                taker_fee_bps=s.taker_fee_bps,
                cost_multiple=s.edge_cost_multiplier,
                max_slippage_bps=s.max_slippage_bps,
                min_notional=s.min_notional_usd,
            ),
            hedge=HedgeConfig(enabled=s.hedge_enabled),
        )


@dataclass(slots=True)
class _SymState:
    kf: KalmanFilter
    vwap: RollingVWAP
    sigma2: float = 1e-8  # var de log-retorno por segundo (EWMA)
    last_obs: Optional[float] = None
    last_obs_ts: Optional[float] = None
    last_eval_ts: float = -1e18  # segundos
    last_trade_ts: float = -1e18  # segundos
    last_reject_ts: float = -1e18  # segundos
    entry_edge_bps: float = 0.0
    pending: bool = False
    pending_since: float = 0.0
    last_signal: Optional[SignalSchema] = None


def _checks_from(d: dict[str, tuple[bool, Optional[float], Optional[float]]]) -> list[RuleCheck]:
    return [RuleCheck(rule=k, passed=ok, value=v, limit=lim) for k, (ok, v, lim) in d.items()]


class ContinuousStrategy:
    def __init__(self, cfg: StrategyConfig | None = None, trace: DecisionTrace | None = None):
        self.cfg = cfg or StrategyConfig()
        self.trace = trace or DecisionTrace()
        self.portfolio = Portfolio(cash=self.cfg.initial_capital, initial_equity=self.cfg.initial_capital)
        self.perf = PerformanceTracker()
        self.fill_vwap = FillVWAP()
        self.hedger = DynamicHedger(self.cfg.hedge)
        self.sym: dict[str, _SymState] = {
            s: _SymState(KalmanFilter(self.cfg.kalman), RollingVWAP()) for s in self.cfg.symbols
        }
        self.marks: dict[str, float] = {}
        self.killed = False
        self.external_kill = False  # espelha coin:kill (setado pelo runner)
        self._day: Optional[int] = None
        self._day_start_equity = self.cfg.initial_capital
        self._last_ts_ms = 0

    # ------------------------------------------------------------------ dados
    def on_trade(self, symbol: str, ts_ms: int, price: float, qty: float) -> None:
        st = self.sym.get(symbol)
        if st:
            st.vwap.update(ms_to_s(ts_ms), price, qty)

    def on_book(self, book: BookSnapshot) -> Optional[OrderIntent]:
        st = self.sym.get(book.symbol)
        if st is None or not book.bids or not book.asks:
            return None
        ts = ms_to_s(book.ts)
        self._last_ts_ms = book.ts
        est = st.kf.update_book(book)
        self.marks[book.symbol] = book.mid
        self._update_sigma(st, ts, est.observed)
        self.perf.mark(ts)
        self._roll_day(book.ts)

        if ts - st.last_eval_ts < self.cfg.min_eval_interval_s:
            return None
        st.last_eval_ts = ts
        return self._evaluate(book, st, ts)

    # -------------------------------------------------------------- decisão
    def _evaluate(self, book: BookSnapshot, st: _SymState, ts: float) -> Optional[OrderIntent]:
        cfg = self.cfg
        sym = book.symbol
        est = st.kf.state
        assert est is not None
        pos = self.portfolio.pos(sym)
        equity = self.portfolio.equity(self.marks)
        ctx = dict(bid=book.best_bid, ask=book.best_ask, inventory_qty=pos.qty)

        # Kill switch diário (fração, como em engine/config.py)
        dd = (self._day_start_equity - equity) / self._day_start_equity
        if not self.killed and dd >= cfg.max_daily_loss_pct:
            self.killed = True
            self.trace.record(book.ts, sym, Action.BLOCKED,
                              f"KILL SWITCH: perda diária {dd * 100:.2f}% >= {cfg.max_daily_loss_pct * 100:.2f}%",
                              checks=[RuleCheck(rule="max_daily_loss_pct", passed=False, value=dd, limit=cfg.max_daily_loss_pct)],
                              **ctx)

        sizing_equity = equity if cfg.compounding else min(equity, cfg.initial_capital)
        max_pos_notional = cfg.max_position_pct * sizing_equity
        q_frac = min(1.0, pos.qty * book.mid / max_pos_notional) if max_pos_notional > 0 else 0.0
        skew = inventory_skew_bps(q_frac, st.sigma2, cfg.skew)
        fair_h = est.fair_forecast * (1 + skew / 1e4)
        ctx["fair"] = fair_h

        if st.pending:
            if ts - st.pending_since < cfg.pending_timeout_s:
                return None
            st.pending = False
            self.trace.record(book.ts, sym, Action.BLOCKED,
                              f"sem resposta do broker em {cfg.pending_timeout_s:g}s: intenção descartada", **ctx)

        # ---------------- posição aberta: avaliar saída
        if pos.qty > 0:
            exit_px = book.best_bid
            net_bps = (exit_px * (1 - cfg.edge.taker_fee_bps / 1e4) / pos.avg_cost - 1) * 1e4
            sell_edge = compute_edge(book, fair_h, Side.SELL, pos.qty * exit_px, EdgeConfig(
                taker_fee_bps=cfg.edge.taker_fee_bps, cost_multiple=cfg.edge.cost_multiple,
                max_slippage_bps=float("inf"), min_notional=0.0, roundtrip=False))
            buy_edge = compute_edge(book, fair_h, Side.BUY, cfg.edge.min_notional, cfg.edge)
            self._publish_signal(book, st, fair_h, skew, buy_edge, sell_edge, Action.HOLD)
            why, flatten = None, False
            if self.killed and cfg.liquidate_on_kill:
                why, flatten = "kill switch: liquidando posição", True
            elif net_bps >= cfg.take_profit_bps:
                why = f"take-profit líquido {net_bps:+.1f}bps >= {cfg.take_profit_bps:g}"
            elif net_bps <= -cfg.stop_loss_bps:
                why = f"stop-loss líquido {net_bps:+.1f}bps <= -{cfg.stop_loss_bps:g}"
            elif sell_edge.passes and net_bps > 0:
                why = f"reversão do modelo: {sell_edge.reason}"
            elif pos.opened_ts is not None and ts - pos.opened_ts >= cfg.max_hold_s:
                why = f"tempo máximo {cfg.max_hold_s / 3600:.1f}h (pnl {net_bps:+.1f}bps)"
            if why and ts - st.last_reject_ts < cfg.cooldown_s:
                self.trace.record(book.ts, sym, Action.HOLD, f"saída pendente após rejeição ({why})",
                                  edge_bps=sell_edge.gross_bps, threshold_bps=sell_edge.required_bps, **ctx)
                return None
            if why:
                st.last_signal.action = Action.FLATTEN if flatten else Action.SELL
                return self._emit(book, st, Side.SELL, pos.qty, exit_px, why, sell_edge, fair_h, ctx, flatten)
            self.trace.record(book.ts, sym, Action.HOLD, f"em posição, pnl líquido {net_bps:+.1f}bps",
                              edge_bps=sell_edge.gross_bps, threshold_bps=sell_edge.required_bps, **ctx)
            return None

        # ---------------- sem posição: avaliar entrada
        room = max_pos_notional - pos.qty * book.mid
        cash_avail = self.portfolio.cash * (1 - cfg.cash_buffer_pct)
        notional = max(0.0, min(room, cash_avail))
        edge = compute_edge(book, fair_h, Side.BUY, max(notional, cfg.edge.min_notional), cfg.edge)
        sell_edge = compute_edge(book, fair_h, Side.SELL, cfg.edge.min_notional, cfg.edge)
        since_trade = ts - st.last_trade_ts
        raw = {
            "warmup": (st.kf.warmed_up(cfg.warmup_updates), float(st.kf.n_updates), float(cfg.warmup_updates)),
            "kill_switch": (not (self.killed or self.external_kill), None, None),
            "session_filter": (self._in_session(ts), None, None),
            "cooldown": (since_trade >= cfg.cooldown_s, min(since_trade, 1e9), cfg.cooldown_s),
            "min_notional": (notional >= cfg.edge.min_notional, notional, cfg.edge.min_notional),
            "max_position_pct": (room > 0, pos.qty * book.mid / sizing_equity if sizing_equity else 0.0, cfg.max_position_pct),
            "max_slippage_bps": (edge.slippage_bps <= cfg.edge.max_slippage_bps, edge.slippage_bps, cfg.edge.max_slippage_bps),
            "edge>=Nx_cost": (edge.gross_bps >= edge.required_bps, edge.gross_bps, edge.required_bps),
        }
        checks = _checks_from(raw)
        failed = [c.rule for c in checks if not c.passed]
        ctx.update(edge_bps=edge.gross_bps, threshold_bps=edge.required_bps, checks=checks)

        if failed:
            risk_fail = set(failed) & {"kill_switch", "min_notional", "max_position_pct", "max_slippage_bps"}
            action = Action.BLOCKED if risk_fail else Action.HOLD
            self._publish_signal(book, st, fair_h, skew, edge, sell_edge, action)
            reason = edge.reason if failed == ["edge>=Nx_cost"] else "travas: " + ",".join(failed)
            self.trace.record(book.ts, sym, action, reason, **ctx)
            return None

        self._publish_signal(book, st, fair_h, skew, edge, sell_edge, Action.BUY)
        qty = notional / book.best_ask
        imb = book_imbalance(book)
        why = (f"{edge.reason}; slip {edge.slippage_bps:.1f}bps; imb {imb:+.2f}; "
               f"tamanho {notional:.2f} USDT ({notional / equity * 100:.0f}% equity)")
        st.entry_edge_bps = edge.gross_bps
        return self._emit(book, st, Side.BUY, qty, book.best_ask, why, edge, fair_h, ctx, False)

    def _emit(self, book, st, side, qty, px, why, edge: EdgeResult, fair, ctx, flatten) -> OrderIntent:
        ctx = {**ctx, "edge_bps": edge.gross_bps, "threshold_bps": edge.required_bps}
        action = Action.FLATTEN if flatten else (Action.BUY if side is Side.BUY else Action.SELL)
        self.trace.record(book.ts, book.symbol, action, why, **ctx)
        st.pending = True
        st.pending_since = ms_to_s(book.ts)
        return OrderIntent(book.symbol, book.ts, side, qty, px, qty * px, why, edge.gross_bps, fair, flatten,
                           meta={"slope_bps_s": st.kf.state.slope_bps_s, "gain": st.kf.state.gain})

    def _publish_signal(self, book, st, fair, skew, buy: EdgeResult, sell: EdgeResult, action: Action) -> None:
        # confiança: quanto do limiar o edge cobre, saturando em 1
        best = max(buy.gross_bps, sell.gross_bps)
        conf = max(0.0, min(1.0, best / buy.required_bps)) if buy.required_bps > 0 else 0.0
        st.last_signal = SignalSchema(
            symbol=book.symbol, ts=book.ts, fair_price=fair, best_bid=book.best_bid, best_ask=book.best_ask,
            edge_buy_bps=buy.gross_bps, edge_sell_bps=sell.gross_bps, cost_bps=buy.cost_bps,
            threshold_bps=buy.required_bps, vwap=st.vwap.value, inventory_skew_bps=skew,
            action=action, confidence=conf,
        )

    # -------------------------------------------------------------- execução
    def on_fill(self, symbol: str, side: Side, qty: float, price: float, ts_ms: int,
                fee_bps: Optional[float] = None) -> float:
        """Chamado quando o paper broker executa a ordem. Retorna PnL realizado."""
        fee = self.cfg.edge.taker_fee_bps if fee_bps is None else fee_bps
        ts = ms_to_s(ts_ms)
        st = self.sym[symbol]
        pos = self.portfolio.pos(symbol)
        entry_ts, entry_cost = pos.opened_ts, pos.avg_cost
        res = self.portfolio.apply_fill(symbol, side, qty, price, fee, ts)
        st.pending = False
        st.last_trade_ts = ts
        self.perf.on_fill(ts)
        self.fill_vwap.add(side.value, price, qty)
        if side is Side.SELL:
            self.perf.on_close(ClosedTrade(symbol, entry_ts or ts, ts, entry_cost, price, qty,
                                           res.realized_pnl, st.entry_edge_bps))
        return res.realized_pnl

    def on_reject(self, symbol: str, ts_ms: int, reason: str) -> None:
        st = self.sym[symbol]
        st.pending = False
        st.last_trade_ts = st.last_reject_ts = ms_to_s(ts_ms)
        self.trace.record(ts_ms, symbol, Action.BLOCKED, f"ordem rejeitada: {reason}")

    def set_external_kill(self, on: bool) -> None:
        """Espelha o kill switch global (Redis ``coin:kill``)."""
        if on != self.external_kill:
            self.external_kill = on
            self.trace.record(self._last_ts_ms or int(time.time() * 1000), "*", Action.BLOCKED if on else Action.HOLD,
                              "kill switch global " + ("ATIVO" if on else "liberado"), force=True)

    # -------------------------------------------------------------- helpers
    def _update_sigma(self, st: _SymState, ts: float, obs: float) -> None:
        if st.last_obs is not None and st.last_obs_ts is not None and ts > st.last_obs_ts:
            dt = ts - st.last_obs_ts
            r = math.log(obs / st.last_obs)
            st.sigma2 = 0.999 * st.sigma2 + 0.001 * (r * r / dt)
        st.last_obs, st.last_obs_ts = obs, ts

    def _in_session(self, ts: float) -> bool:
        if not self.cfg.session_filter:
            return True
        h = time.gmtime(ts).tm_hour
        return any(a <= h < b for a, b in self.cfg.session_hours_utc)

    def _roll_day(self, ts_ms: int) -> None:
        day = int(ts_ms // 86_400_000)
        if day != self._day:
            first = self._day is None
            self._day = day
            self._day_start_equity = self.portfolio.equity(self.marks) if not first else self.portfolio.initial_equity
            if self.killed:
                self.trace.record(ts_ms, "*", Action.HOLD, "novo dia UTC: kill switch diário rearmado", force=True)
            self.killed = False

    # -------------------------------------------------------------- saídas p/ dashboard
    def signal(self, symbol: str) -> Optional[SignalSchema]:
        st = self.sym.get(symbol)
        return st.last_signal if st else None

    def kalman_state(self, symbol: str):
        st = self.sym.get(symbol)
        return st.kf.state.to_schema(symbol) if st and st.kf.state else None

    def portfolio_schema(self, mode: TradeMode = TradeMode.PAPER) -> PortfolioSchema:
        eq = self.portfolio.equity(self.marks)
        perf = self.perf.summary()
        positions = []
        for s, p in self.portfolio.positions.items():
            mark = self.marks.get(s, p.avg_cost)
            notional = p.qty * mark
            positions.append(PositionSchema(
                symbol=s, ts=self._last_ts_ms, qty=p.qty, avg_price=p.avg_cost, mark_price=mark,
                notional_usd=notional, unrealized_pnl_usd=p.qty * (mark - p.avg_cost),
                realized_pnl_usd=p.realized_pnl, exposure_pct=notional / eq if eq else 0.0,
            ))
        return PortfolioSchema(
            ts=self._last_ts_ms, mode=mode, cash_usd=self.portfolio.cash, equity_usd=eq,
            starting_equity_usd=self.portfolio.initial_equity, day_start_equity_usd=self._day_start_equity,
            realized_pnl_usd=self.portfolio.realized_pnl(), unrealized_pnl_usd=self.portfolio.unrealized_pnl(self.marks),
            positions=positions,
            matched_inventory_pct=self.portfolio.matched_inventory(),
            position_imbalance_pct=self.portfolio.position_imbalance(self.marks),
            trades_count=perf["trades"], win_rate=perf["win_rate_pct"] / 100.0,
            avg_trade_pnl_usd=perf["pnl_mean"], median_trade_pnl_usd=perf["pnl_median"],
            trades_per_hour=perf["trades_per_hour"],
        )

    def analytics(self) -> dict:
        """Extras para o dashboard que não estão no contrato v1: bowtie, ACF,
        VWAP, hedge e contagem de decisões (serializável em JSON)."""
        exposures = {s: self.portfolio.exposure(s, self.marks.get(s, 0.0)) for s in self.sym}
        self.hedger.on_prices(dict(self.marks))
        hedge = self.hedger.intent(exposures)
        kal = {}
        for s, st in self.sym.items():
            k = st.kf.state
            if k is not None:
                kal[s] = {"acf": st.kf.acf(20), "fair_forecast": k.fair_forecast, "slope_bps_s": k.slope_bps_s,
                          "fair_std_bps": k.fair_std_bps, "q_scale": k.q_scale, "vwap": st.vwap.value}
        return {
            "performance": self.perf.summary(),
            "bowtie": payoff_bowtie(self.perf.trades),
            "kalman": kal,
            "fill_vwap": {"buy": self.fill_vwap.buy, "sell": self.fill_vwap.sell},
            "fees_paid_usd": self.portfolio.fees_paid,
            "daily_kill": self.killed,
            "hedge": {"enabled": hedge.enabled, "action": hedge.action, "target_notional": hedge.target_notional,
                      "betas": hedge.betas, "reason": hedge.reason},
            "decision_counts": dict(self.trace.counts),
        }
