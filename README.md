# coin-quant-bot

Plataforma de trading quantitativo (Binance Spot) com **paper trading por padrão**
(`DRY_RUN=true`) e dashboard em tempo real.

> Esqueleto inicial. Contratos compartilhados: `engine/schemas.py`,
> `engine/config.py`, `engine/bus.py` e `docs/ws-protocol.md`.

| pasta | conteúdo |
|---|---|
| `backend/app` | FastAPI: REST + `/ws` (fan-out do Redis) |
| `engine/connectors` | Binance WS (L2, aggTrades, ticker) |
| `engine/models` | Kalman, Edge, VWAP, inventário, hedge |
| `engine/execution` | paper broker, fila de ordens, live broker (bloqueado) |
| `engine/risk` | kill switch, limites, slippage guard |
| `engine/trace` | Decision Trace |
| `engine/sim` | replay histórico + stream ao vivo |
| `frontend` | React + TS + Tailwind dashboard |
