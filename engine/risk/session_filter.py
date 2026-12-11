"""Filtro de horário opcional (sessões de maior liquidez, em UTC).

Janelas em horas inteiras, como em SESSION_HOURS_UTC="07-11,13-17".
Uma janela pode cruzar a meia-noite (ex. "22-02").
"""
from __future__ import annotations

from datetime import datetime, timezone


class SessionFilter:
    def __init__(self, windows: list[tuple[int, int]], enabled: bool = False) -> None:
        self.enabled = enabled
        self.windows = windows

    def is_open(self, ts_ms: int | None = None) -> bool:
        if not self.enabled:
            return True
        dt = (datetime.now(timezone.utc) if ts_ms is None
              else datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc))
        h = dt.hour + dt.minute / 60
        for start, end in self.windows:
            if start <= end:
                if start <= h < end:
                    return True
            elif h >= start or h < end:
                return True
        return False
