"""Decision Trace: registro linha a linha de cada decisão do motor, com motivo.

Cada avaliação vira um ``schemas.DecisionTraceEntry`` (contrato compartilhado),
inclusive as que resultam em HOLD/BLOCKED. ``message`` é a linha monoespaçada
pronta para o console "Decision Trace / Flip Log" do dashboard. As entradas
ficam num ring buffer, podem ser gravadas em JSONL e repassadas a assinantes
(ex.: publicador do bus no tópico ``trace``).
"""
from __future__ import annotations

import json
import time
from collections import deque
from pathlib import Path
from typing import Callable, Iterable, Optional

from engine.schemas import Action, DecisionTraceEntry, RuleCheck


def format_line(
    ts_ms: int,
    symbol: str,
    action: Action,
    reason: str,
    fair: Optional[float] = None,
    bid: Optional[float] = None,
    ask: Optional[float] = None,
    edge_bps: Optional[float] = None,
    threshold_bps: Optional[float] = None,
    inventory_qty: Optional[float] = None,
    checks: Iterable[RuleCheck] = (),
) -> str:
    t = time.strftime("%H:%M:%S", time.gmtime(ts_ms / 1000)) + f".{int(ts_ms % 1000):03d}"
    parts = [f"{t}Z", f"{symbol:<9}", f"{action.value:<7}"]
    if fair is not None:
        parts.append(f"fair={fair:.6g}")
    if bid is not None and ask is not None:
        parts.append(f"bbo={bid:.6g}/{ask:.6g}")
    if edge_bps is not None:
        thr = f"/{threshold_bps:.1f}" if threshold_bps is not None else ""
        parts.append(f"edge={edge_bps:+.1f}{thr}bps")
    if inventory_qty is not None:
        parts.append(f"inv={inventory_qty:.6g}")
    failed = [c.rule for c in checks if not c.passed]
    if failed:
        parts.append("fail=" + ",".join(failed))
    parts.append("| " + reason)
    return " ".join(parts)


class DecisionTrace:
    """Ring buffer de decisões.

    HOLDs acontecem a cada avaliação; por padrão são só contados (``counts``)
    e amostrados a cada ``hold_sample_ms`` por símbolo, para o console não
    virar ruído.
    """

    def __init__(
        self,
        maxlen: int = 5000,
        jsonl_path: str | Path | None = None,
        hold_sample_ms: int = 10_000,
    ):
        self.buf: deque[DecisionTraceEntry] = deque(maxlen=maxlen)
        self.hold_sample_ms = hold_sample_ms
        self._last_hold: dict[str, int] = {}
        self._seq = 0
        self._fh = open(jsonl_path, "a", encoding="utf-8") if jsonl_path else None
        self._subs: list[Callable[[DecisionTraceEntry], None]] = []
        self.counts: dict[str, int] = {a.value: 0 for a in Action}

    def subscribe(self, fn: Callable[[DecisionTraceEntry], None]) -> None:
        self._subs.append(fn)

    def record(
        self,
        ts: int,
        symbol: str,
        action: Action,
        reason: str,
        *,
        fair: Optional[float] = None,
        bid: Optional[float] = None,
        ask: Optional[float] = None,
        edge_bps: Optional[float] = None,
        threshold_bps: Optional[float] = None,
        inventory_qty: Optional[float] = None,
        checks: Optional[list[RuleCheck]] = None,
        order_id: Optional[str] = None,
        force: bool = False,
    ) -> Optional[DecisionTraceEntry]:
        self.counts[action.value] = self.counts.get(action.value, 0) + 1
        if action is Action.HOLD and not force:
            last = self._last_hold.get(symbol)
            if last is not None and ts - last < self.hold_sample_ms:
                return None
            self._last_hold[symbol] = ts
        checks = checks or []
        self._seq += 1
        entry = DecisionTraceEntry(
            id=f"{ts}-{self._seq}",
            ts=ts,
            symbol=symbol,
            action=action,
            message=format_line(ts, symbol, action, reason, fair, bid, ask, edge_bps, threshold_bps, inventory_qty, checks),
            fair_price=fair,
            best_bid=bid,
            best_ask=ask,
            edge_bps=edge_bps,
            threshold_bps=threshold_bps,
            inventory_qty=inventory_qty,
            checks=checks,
            order_id=order_id,
        )
        self.buf.append(entry)
        if self._fh:
            self._fh.write(entry.model_dump_json() + "\n")
        for fn in self._subs:
            fn(entry)
        return entry

    def tail(self, n: int = 100) -> list[DecisionTraceEntry]:
        return list(self.buf)[-n:] if n > 0 else []

    def lines(self, n: int = 100) -> list[str]:
        return [e.message for e in self.tail(n)]

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None
