# Protocolo WebSocket (backend → frontend)

Versão do contrato: `1.0.0` (`engine/schemas.py::SCHEMA_VERSION`).

## Fluxo

```
Binance WS ──► engine (connectors → models → risk → execution → trace)
                 │  publica JSON em Redis pub/sub: canal  coin:<topic>
                 ▼
               api (FastAPI) assina coin:*  ──► /ws  ──► frontend
```

- Endpoint: `ws://<host>:8000/ws`
- Query opcional: `?symbols=BTC/USDT,ETH/USDT&topics=tick,signal,fill`
  (padrão: todos os símbolos e tópicos).
- Codificação: JSON texto (UTF-8). Um envelope por frame.
- O servidor agrega (`throttle`) `tick`, `book` e `kalman` a no máximo
  `WS_MAX_HZ` (padrão 10 Hz) por símbolo. `fill`, `order`, `trace` e `risk`
  nunca são descartados.

## Envelope

```json
{ "v": "1.0.0", "topic": "signal", "ts": 1765428739123, "symbol": "BTC/USDT", "data": { ... } }
```

| campo    | tipo           | descrição                                    |
|----------|----------------|----------------------------------------------|
| `v`      | string         | versão do schema                             |
| `topic`  | string         | ver tabela abaixo                            |
| `ts`     | int (ms UTC)   | horário do evento                            |
| `symbol` | string \| null | `"BTC/USDT"`; null em eventos globais        |
| `data`   | object         | payload = modelo pydantic serializado        |

## Tópicos

| topic       | `data` (modelo em schemas.py) | frequência         | módulos do dashboard            |
|-------------|-------------------------------|--------------------|---------------------------------|
| `hello`     | `{server, schema, mode, dry_run, symbols, config}` | 1x ao conectar | TopBar |
| `tick`      | `Tick`                        | ≤ 10 Hz/símbolo    | TopBar, ticker                  |
| `book`      | `OrderBookL2` (top 20)        | ≤ 4 Hz/símbolo     | Ask Curve / profundidade        |
| `trade`     | `Trade` (mercado público)     | agregado 4 Hz      | Fill Arrival (contexto)         |
| `kalman`    | `KalmanState`                 | ≤ 10 Hz/símbolo    | Kalman, Edge Oscillator         |
| `signal`    | `Signal`                      | a cada decisão     | Edge Oscillator, Fill Arrival   |
| `order`     | `Order`                       | evento             | Live Trades, Decision Trace     |
| `fill`      | `Fill`                        | evento             | Live Trades, Wallet/PnL, Bowtie |
| `portfolio` | `Portfolio`                   | 1 Hz + após fill   | Wallet/PnL, Inventory & Hedge, Phase Portrait, TopBar |
| `risk`      | `RiskState`                   | 1 Hz + mudança     | TopBar, alertas                 |
| `trace`     | `DecisionTraceEntry`          | evento             | Decision Trace / Flip Log       |
| `analytics` | `{ts, performance, bowtie, kalman{acf,…}, fill_vwap, hedge, decision_counts}` | 1 Hz | Payoff Bowtie, Kalman (ACF), Inventory & Hedge |
| `heartbeat` | `{seq}`                       | 1 Hz               | indicador de conexão            |
| `error`     | `{code, message}`             | evento             | alertas                         |

## Mensagens do cliente → servidor

```json
{ "op": "subscribe",   "symbols": ["SOL/USDT"], "topics": ["kalman"] }
{ "op": "unsubscribe", "topics": ["book"] }
{ "op": "ping" }
```

Comandos que mudam estado (kill switch, reset paper) **não** passam pelo WS:
usar REST.

## REST (api)

| método | rota                     | descrição                                   |
|--------|--------------------------|---------------------------------------------|
| GET    | `/health`                | status                                       |
| GET    | `/config`                | config efetiva (sem segredos)               |
| GET    | `/snapshot`              | último estado de cada tópico (bootstrap)    |
| GET    | `/history/fills?limit=`  | fills persistidos (Timescale)               |
| GET    | `/history/trace?limit=`  | decision trace persistido                   |
| POST   | `/risk/kill`             | aciona kill switch (`{reason}`)             |
| POST   | `/risk/resume`           | libera kill switch (exige `KILL_RESUME_TOKEN`) |

## Redis

- Pub/sub: `coin:<topic>` (ex. `coin:fill`). Payload = envelope JSON.
- Último valor: `coin:last:<topic>:<symbol|_>` (string JSON), usado por `/snapshot`.
- Kill switch: chave `coin:kill` (`"1"` = parado). Engine checa a cada ciclo.
