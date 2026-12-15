"""Painel PAPER da estratégia "tendência semanal" (BTC/ETH, média de 200 dias).

    python -m scripts.run_trend          # http://localhost:5176

Sem Docker, sem chaves: só dados públicos da Binance. Atualiza preços a cada
5 min e decide uma vez por semana (fechamento de domingo, UTC). Estado em
data/state/trend_weekly.json.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from engine.trend.weekly import WeeklyTrend

PAGE = Path(__file__).with_name("trend_page.html")
log = logging.getLogger("trend")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if os.environ.get("DRY_RUN", "true").lower() != "true":
        raise SystemExit("run_trend: só roda em PAPER (DRY_RUN=true).")
    symbols = [s.strip() for s in os.environ.get("TREND_SYMBOLS", "BTC/USDT,ETH/USDT").split(",")]
    bot = WeeklyTrend(symbols, os.environ.get("TREND_STATE", "data/state/trend_weekly.json"),
                      capital=float(os.environ.get("TREND_CAPITAL", "100")))
    lock = threading.Lock()

    def loop() -> None:
        while True:
            try:
                with lock:
                    bot.step()
                log.info("equity %.4f USDT | %s", bot.s.equity(),
                         ", ".join(f"{s}: {'IN' if bot.s.qty.get(s) else 'USDT'}" for s in symbols))
            except Exception as e:  # rede caiu etc.: tenta de novo no próximo ciclo
                log.warning("falha ao atualizar: %s", e)
            time.sleep(300)

    threading.Thread(target=loop, daemon=True).start()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # silencioso
            pass

        def do_GET(self):
            if self.path.startswith("/state"):
                with lock:
                    body = json.dumps(bot.snapshot(), ensure_ascii=False).encode()
                ctype = "application/json"
            else:
                body = PAGE.read_bytes()
                ctype = "text/html; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    port = int(os.environ.get("TREND_PORT", "5176"))
    log.info("painel tendência semanal (PAPER) em http://localhost:%d", port)
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()


if __name__ == "__main__":
    main()
