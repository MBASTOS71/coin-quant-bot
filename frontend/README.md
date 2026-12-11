# Dashboard (frontend)

React 19 + TypeScript + Vite + Tailwind v4. Dark mode estilo terminal quant
(`#0B0E14`, esmeralda = compra/lucro, coral = venda/risco, âmbar = alerta,
números monoespaçados com `tabular-nums`).

## Rodar

```bash
cd frontend
npm install

# 1) sozinho, com o simulador embutido no navegador
npm run dev:mock          # http://localhost:5173

# 2) com o mock WS local (mesmo contrato do backend em :8000)
npm run mock              # ws://localhost:8000/ws, /snapshot, /risk/kill|resume
npm run dev               # outro terminal

# 3) com o backend real (docker compose): só npm run dev, ou o serviço `web`
```

Parâmetros de URL úteis: `?mock` (força o simulador), `?ws=ws://host:8000/ws`,
`?api=http://host:8000`, `?nofallback` (não cai para o simulador se o backend
estiver fora). Sem `?nofallback`, depois de 3 falhas de conexão o dashboard
passa para o simulador e mostra o badge `MOCK FEED`.

| variável        | padrão                       | uso                         |
|-----------------|------------------------------|-----------------------------|
| `VITE_WS_URL`   | `ws://<host>:8000/ws`        | `mock` = simulador embutido |
| `VITE_API_URL`  | `http://<host>:8000`         | `/snapshot`, `/risk/*`      |

## Contrato

Consome `docs/ws-protocol.md` (schema 1.0.0). `src/lib/schema.ts` espelha
`engine/schemas.py`; `src/lib/store.ts::apply()` converte os envelopes para o
modelo interno (`src/lib/model.ts`). Kill switch usa REST (`POST /risk/kill`;
liberar pede o `KILL_RESUME_TOKEN`). Todo campo `*_pct` e `win_rate` do contrato é
fração 0..1 (como em `engine/config.py`); o front converte para % só na
exibição (`pct()` em `lib/theme.ts`). VWAP de fills é calculado por ativo e
por lado a partir dos fills recebidos (`fillVwap()` em `lib/store.ts`).

## Performance

- Envelopes vão para uma fila; a store é atualizada **uma vez por
  `requestAnimationFrame`** (`lib/ws.ts`). Buffers são mutáveis e circulares
  (`lib/store.ts`), sem cópia por mensagem.
- Cada painel redesenha no seu ritmo com `useTick(ms)` (250 ms a 3 s).
- Séries em Lightweight Charts (canvas); heatmap, bowtie, ACF, fase e
  multi-ativos em ECharts (canvas, `animation: false`, `lazyUpdate`).
- Three.js só é baixado quando o Torus 3D é ligado, e renderiza a ~30 fps.

## Módulos

| # | módulo | arquivo | tópicos |
|---|--------|---------|---------|
| 1 | Top bar + ticker (PAPER/LIVE, DRY_RUN, spot, matched inv, imbalance, UTC, kill switch) | `modules/TopBar.tsx` | hello, tick, portfolio, risk, fill |
| 2 | Wallet / PnL + Payoff Bowtie | `modules/WalletPnL.tsx` | portfolio, analytics.bowtie/performance |
| 3 | Model-Book Edge Oscillator + Ask Curve | `modules/EdgeOscillator.tsx`, `modules/AskCurve.tsx` | kalman, signal, tick, book, fill |
| 4 | Fill Arrival heatmap | `modules/FillArrival.tsx` | fill |
| 5 | Live Trades (BUY/SELL/SETTLED/HEDGED) | `modules/LiveTrades.tsx` | fill |
| 6 | Quant Metrics · Inventory & Hedge | `modules/InventoryHedge.tsx` | kalman, portfolio, analytics.hedge |
| 7 | State-Space Estimator (Kalman, inovações, ganho, ACF) | `modules/KalmanPanel.tsx` | kalman, analytics.kalman (ACF; fallback local) |
| 8 | Decision Trace + Inventory Phase Portrait | `modules/DecisionTrace.tsx` | trace, order, error, portfolio, analytics.decision_counts |
| 9 | Neural Shell · Correlation Torus (3D, toggle) | `modules/Torus.tsx` | kalman, book |

Clique num preço da top bar para trocar o ativo dos painéis 3 e 7.

## Simulador (`src/mock/engine.ts`)

Dados **sintéticos**: passeio aleatório com fator comum + ruído de
microestrutura AR(1), Kalman local-level sobre o microprice, edge =
(fair − ask)/ask, entrada só com edge ≥ 2× custo round-trip, 20% do equity
por posição, min notional 10 USDT, slippage máx 10 bps, kill switch em −3% no
dia. Banca de 100 USDT com compounding. Serve para validar o dashboard, não
como backtest.
