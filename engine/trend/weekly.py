"""Estratégia "tendência semanal" em PAPER, com dados reais da Binance.

Regra (a mesma do teste de 3 anos): metade da banca para cada ativo. Uma vez
por semana, no fechamento do candle diário de domingo (UTC), o ativo fica
comprado se o preço de fechamento estiver acima da média dos últimos 200
fechamentos diários; senão, fica em USDT. Taxa de 0,10% por operação.

Nunca envia ordem real: não usa chave de API, só dados públicos
(``api.binance.com``). Estado salvo em JSON e retomado ao religar.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

log = logging.getLogger("trend.weekly")

REST = os.environ.get("BINANCE_REST_URL", "https://api.binance.com")
SMA_DAYS = 200
DAY_MS = 86_400_000


def _get(url: str, timeout: float = 15.0):
    req = urllib.request.Request(url, headers={"User-Agent": "coin-quant-bot/paper"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (URL fixa, pública)
        return json.load(r)


def daily_closes(symbol: str, n: int = SMA_DAYS + 10) -> list[tuple[int, float]]:
    """[(open_time_ms, close)] só de candles diários já fechados."""
    rows = _get(f"{REST}/api/v3/klines?symbol={symbol.replace('/', '')}&interval=1d&limit={n + 1}")
    now = int(time.time() * 1000)
    return [(int(r[0]), float(r[4])) for r in rows if int(r[6]) < now]


def last_price(symbol: str) -> float:
    return float(_get(f"{REST}/api/v3/ticker/price?symbol={symbol.replace('/', '')}")["price"])


@dataclass
class TrendState:
    symbols: list[str]
    capital: float = 100.0
    fee: float = 0.001
    cash: float = 100.0
    qty: dict[str, float] = field(default_factory=dict)
    trades: int = 0
    fees: float = 0.0
    last_day_ms: int = 0              # último candle de domingo já processado
    started_at: str = ""
    decisions: list[dict] = field(default_factory=list)   # mais recente primeiro
    curve: list[list[float]] = field(default_factory=list)  # [ts_ms, equity]
    marks: dict[str, float] = field(default_factory=dict)
    sma: dict[str, float] = field(default_factory=dict)
    close: dict[str, float] = field(default_factory=dict)

    def equity(self) -> float:
        return self.cash + sum(q * self.marks.get(s, 0.0) for s, q in self.qty.items())


class WeeklyTrend:
    def __init__(self, symbols: list[str], path: str | Path, capital: float = 100.0, fee: float = 0.001):
        self.path = Path(path)
        st = self._load()
        if st is None or st.symbols != symbols or st.capital != capital:
            st = TrendState(symbols=symbols, capital=capital, fee=fee, cash=capital,
                            qty={s: 0.0 for s in symbols},
                            started_at=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
        self.s = st

    # ------------------------------------------------------------ estado
    def _load(self) -> TrendState | None:
        try:
            return TrendState(**json.loads(self.path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return None
        except Exception as e:
            log.warning("estado ilegível (%s); começando do zero", e)
            return None

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self.s), ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    # ------------------------------------------------------------ lógica
    def _log(self, ts: int, sym: str, action: str, msg: str, **kw) -> None:
        self.s.decisions.insert(0, {"ts": ts, "symbol": sym, "action": action, "msg": msg, **kw})
        del self.s.decisions[200:]

    def step(self, now_ms: int | None = None) -> None:
        """Atualiza preços e, se houver candle de domingo novo, decide."""
        now_ms = now_ms or int(time.time() * 1000)
        s = self.s
        data = {sym: daily_closes(sym) for sym in s.symbols}
        for sym in s.symbols:
            s.marks[sym] = last_price(sym)
        # último candle de domingo fechado (o mesmo para os ativos)
        sundays = [t for t, _ in data[s.symbols[0]]
                   if dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).weekday() == 6]
        first_run = s.last_day_ms == 0
        target_day = sundays[-1] if sundays else 0
        for sym in s.symbols:
            closes = data[sym]
            upto = [c for t, c in closes if t <= target_day] if not first_run else [c for _, c in closes]
            if len(upto) >= SMA_DAYS:
                s.sma[sym] = sum(upto[-SMA_DAYS:]) / SMA_DAYS
                s.close[sym] = upto[-1]
        if first_run or target_day > s.last_day_ms:
            day = dt.datetime.fromtimestamp((target_day if not first_run else now_ms) / 1000, dt.timezone.utc).strftime("%Y-%m-%d")
            for sym in s.symbols:
                self._decide(sym, now_ms, day)
            s.last_day_ms = target_day if target_day else now_ms
        eq = s.equity()
        if not s.curve or now_ms - s.curve[-1][0] >= 3_600_000:
            s.curve.append([now_ms, round(eq, 6)])
            del s.curve[:-24 * 120]
        self.save()

    def _decide(self, sym: str, ts: int, day: str) -> None:
        s = self.s
        sma, close, px = s.sma.get(sym), s.close.get(sym), s.marks.get(sym)
        if not sma or not close or not px:
            return
        on = close > sma
        dist = (close / sma - 1) * 100
        held = s.qty.get(sym, 0.0) > 0
        others_in = sum(1 for x in s.symbols if x != sym and s.qty.get(x, 0.0) > 0)
        if on and not held:
            usd = s.cash if others_in == len(s.symbols) - 1 else s.cash / max(1, len(s.symbols) - others_in)
            fee = usd * s.fee
            s.qty[sym] = (usd - fee) / px
            s.cash -= usd
            s.fees += fee
            s.trades += 1
            self._log(ts, sym, "BUY", f"{day}: fechamento {close:,.2f} acima da média 200d {sma:,.2f} ({dist:+.1f}%): comprou {usd:.2f} USDT", price=px, usd=usd)
        elif not on and held:
            usd = s.qty[sym] * px
            fee = usd * s.fee
            s.cash += usd - fee
            s.qty[sym] = 0.0
            s.fees += fee
            s.trades += 1
            self._log(ts, sym, "SELL", f"{day}: fechamento {close:,.2f} abaixo da média 200d {sma:,.2f} ({dist:+.1f}%): vendeu {usd:.2f} USDT", price=px, usd=usd)
        else:
            state = "segue comprado" if held else "segue em USDT"
            self._log(ts, sym, "HOLD", f"{day}: {state} (fechamento {dist:+.1f}% vs média 200d)", price=px)

    def snapshot(self) -> dict:
        s = self.s
        nxt = dt.datetime.now(dt.timezone.utc).date()
        nxt += dt.timedelta(days=(6 - nxt.weekday()) % 7 + 1)  # segunda 00:00 UTC (fecha o domingo)
        return {
            **asdict(s), "equity": s.equity(), "return_pct": (s.equity() / s.capital - 1) * 100,
            "next_check": f"{nxt.isoformat()} 00:00 UTC", "mode": "PAPER", "dry_run": True,
        }
