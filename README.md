# coin-quant-bot

Plataforma de trading quantitativo para **Binance Spot** com motor de preço justo
(Filtro de Kalman), cálculo de *Edge*, gestão de risco e dashboard em tempo real.

> **Padrão seguro:** tudo roda em **paper trading** (`DRY_RUN=true`) com dados
> reais de mercado via WebSocket. Nenhuma ordem real é enviada sem as travas da
> seção [Checklist antes de capital real](#checklist-de-segurança-antes-de-capital-real).

Pares iniciais: `BTC/USDT`, `ETH/USDT`, `SOL/USDT`, `SUI/USDT`.
Banca simulada: **100 USDT**, giro 24/7 com *compounding*, hedge desligado.

---

## Sumário

1. [Arquitetura](#arquitetura)
2. [Como rodar](#como-rodar)
3. [Simulador (live, replay, sintético)](#simulador)
   - [Backtest em segundos](#backtest-em-segundos)
4. [Variáveis de ambiente](#variáveis-de-ambiente)
5. [Fórmulas dos indicadores](#fórmulas-dos-indicadores)
6. [Checklist de segurança antes de capital real](#checklist-de-segurança-antes-de-capital-real)
7. [Testes](#testes)

---

## Arquitetura

```
             ┌──────────────── engine (python -m engine.main) ────────────────┐
Binance WS ─►│ sim/ (live | replay | synthetic)  →  pipeline:                 │
 depth20     │   models/  Kalman · Edge · VWAP · inventário · hedge(off)      │
 aggTrade    │   risk/    kill switch · limites · slippage guard              │
             │   execution/ paper_broker · fila de ordens · live (bloqueado)  │
             │   trace/   Decision Trace                                      │
             └───────────────┬────────────────────────────────────────────────┘
                             │ Redis pub/sub  coin:<topic>
                             ▼
             api (FastAPI)  REST + /ws  ──►  web (React + TS + Tailwind)
                             │
                        TimescaleDB (fills, ordens, trace, snapshots)
```

| pasta | conteúdo |
|---|---|
| `engine/schemas.py` | **contrato compartilhado** (pydantic) entre todos os módulos |
| `engine/config.py` | configuração via env, travas de modo LIVE |
| `engine/bus.py` | publicação no Redis (envelopes WS, último valor, kill switch) |
| `engine/main.py` | processo do engine: fonte → pipeline → Redis |
| `engine/sim/` | fontes de mercado: `live`, `replay`, `synthetic`, download de histórico |
| `engine/connectors/` | conectores Binance (L2, trades, ticker) |
| `engine/models/` | Kalman, Edge, VWAP, inventário, hedge |
| `engine/execution/` | paper broker, fila de ordens, live broker (bloqueado) |
| `engine/risk/` | kill switch, limites, slippage guard |
| `engine/trace/` | Decision Trace |
| `backend/app/` | API gateway (REST + `/ws`) |
| `frontend/` | dashboard |
| `infra/` | Dockerfiles, nginx, schema Timescale |
| `docs/ws-protocol.md` | protocolo WebSocket backend → frontend |

O pipeline quantitativo é plugável: `engine/pipeline.py` expõe
`build_pipeline(settings, bus)` e um objeto com `async on_event(ev)`. Sem ele, o
engine publica só dados de mercado (útil para validar o dashboard).

## Como rodar

Pré-requisitos: Docker + Docker Compose. Para desenvolvimento local, Python 3.12+ e Node 20+.

```bash
git clone https://github.com/MBASTOS71/coin-quant-bot && cd coin-quant-bot
cp .env.example .env            # já vem em DRY_RUN=true
docker compose up --build -d    # redis, timescale, engine, api, web
```

| serviço | URL |
|---|---|
| Dashboard | http://localhost:5173 |
| API | http://localhost:8000 (`/health`, `/config`, `/snapshot`, `/docs`) |
| WebSocket | ws://localhost:8000/ws |

As portas ficam presas a `127.0.0.1` (não expostas na rede).

Atalhos do `Makefile`:

```bash
make up        # paper com dados ao vivo
make sim       # mercado sintético offline (não precisa de internet)
make history   # baixa 1 dia de aggTrades públicos para data/replay
make replay    # replay histórico a 10x
make logs
make down
```

Sem Docker:

```bash
make setup && cp .env.example .env
# ajuste REDIS_URL=redis://localhost:6379/0 no .env e suba um redis local
.venv/bin/python -m engine.main
.venv/bin/uvicorn backend.app.main:app --port 8000
```

Sem Docker e sem Redis (mais simples, inclusive no Windows): engine e API num processo só,
com Redis em memória (fakeredis) e sem histórico do Timescale. Recusa iniciar se `DRY_RUN` não for `true`.

```bash
python -m venv .venv && .venv/bin/python -m pip install -r requirements-dev.txt   # Windows: .venv\Scripts\python
cp .env.example .env
.venv/bin/python -m scripts.run_local      # API em http://localhost:8000  (ou: make local)
cd frontend && npm ci && npx vite          # dashboard em http://localhost:5173
```

No Windows, `scripts\iniciar_simulacao.bat` (duplo clique) liga o motor, o dashboard e abre o navegador.
A simulação salva o estado a cada minuto em `data/state/paper_state.pkl` (`STATE_PATH`) e, ao religar,
retoma saldo, posições, trades e Decision Trace. Após uma pausa de mais de 5 min os modelos (Kalman,
VWAP) reiniciam e reaquecem; a contabilidade é mantida. Para começar do zero, apague esse arquivo.

Se o log mostrar `Binance WS erro` em loop, a rede provavelmente bloqueia a porta 9443:
descomente `BINANCE_WS_URL=wss://data-stream.binance.vision` no `.env` (endpoint oficial só de
dados de mercado, porta 443).

## Simulador

`DATA_SOURCE` escolhe a fonte de mercado. Todas emitem os mesmos eventos
(`OrderBookL2`, `Trade`, `Tick`), então o resto do sistema não muda.

| `DATA_SOURCE` | o que faz | quando usar |
|---|---|---|
| `live` (padrão) | WebSocket público da Binance (`depth20@100ms` + `aggTrade`). Paper trading com dados reais. | validar estratégia ao vivo |
| `replay` | reproduz histórico de `data/replay/` em ordem cronológica, multi-ativo, com velocidade `REPLAY_SPEED` | backtest rápido, demo, depuração |
| `synthetic` | GBM com saltos, offline e determinístico | testes, sem internet |

### Baixando histórico

```bash
python -m engine.sim.history --symbols BTC/USDT,ETH/USDT,SOL/USDT,SUI/USDT --days 2 --kind aggTrades
# ou candles de 1 min (bem mais leve):
python -m engine.sim.history --days 7 --kind klines
```

Fonte preferida: dumps diários de `data.binance.vision`; se o dia ainda não foi
publicado, usa a REST pública (`/api/v3/aggTrades`, `/api/v3/klines`). Os
arquivos são normalizados para `data/replay/<PAR>/aggTrades-AAAA-MM-DD.csv.gz`
(timestamps em µs dos dumps de 2025+ são convertidos para ms).

**Limitação do replay:** livro L2 histórico não é público, então o replay
**sintetiza** o livro em torno de cada trade (spread e profundidade típicos por
ativo, `engine/sim/book_synth.py`). Serve para exercitar o pipeline e o
dashboard, não para medir edge de microestrutura. Para isso use `live`.
Com só klines, cada candle vira 4 trades (alta: O→L→H→C; baixa: O→H→L→C).

### Backtest em segundos

Um comando baixa dados recentes da Binance (sem chave), roda a estratégia completa
(Kalman → Edge → travas de risco → execução taker) sobre a banca de 100 USDT,
descontando 0,10% de taxa em cada perna, e imprime o relatório:

```bash
python -m engine.sim.backtest                         # últimos 3 dias, candles 1m, 4 pares (~5-10 s)
python -m engine.sim.backtest --days 1 --interval 1s  # mais resolução (~10 s)
python -m engine.sim.backtest --days 7 --symbols SOL/USDT,SUI/USDT
python -m engine.sim.backtest --fee-bps 7.5           # simulando desconto com BNB
python -m engine.sim.backtest --json --equity-csv equity.csv
make backtest
```

O relatório traz: período, equity final e retorno, PnL líquido (realizado e aberto),
**taxas pagas** e PnL bruto antes das taxas, max drawdown, se o kill switch diário
disparou, trades fechados, win rate, média/mediana por trade, profit factor,
trades/hora, PnL por par, posições abertas, contagem de decisões, as últimas linhas
do Decision Trace e um buy & hold de referência.

Como a ordem é executada: o sinal gerado num livro é preenchido no livro seguinte do
mesmo par (1 update de latência), varrendo os níveis; compra com slippage acima de
`MAX_SLIPPAGE_BPS` é rejeitada. Os limites vêm do `.env` (20%/posição, 3%/dia,
edge ≥ 2× custos, min notional 10 USDT, compounding).

**Leia o resultado com cuidado:** os preços, a volatilidade e as taxas são reais, mas o
livro L2 é sintetizado (spread típico do ativo, profundidade simétrica). O backtest
valida estratégia e travas de risco; não prova que o edge existe. Isso só o paper
trading ao vivo mostra.

Depende do motor quant (`engine/strategy`, `engine/models`, `engine/backtest`).

## Outros mercados: ações dos EUA e câmbio (paper)

O mesmo motor roda em instâncias separadas, ao lado da cripto, cada uma com
porta, estado salvo e símbolos próprios. Só dados de mercado vêm de fora; a
execução é sempre o paper broker (LIVE é recusado para esses mercados).

| instância | dados ao vivo (grátis) | dashboard | API | config | atalho |
|---|---|---|---|---|---|
| cripto | Binance (público) | :5173 | :8000 | `.env` | `scripts\iniciar_simulacao.bat` |
| ações/ETFs EUA | Alpaca, feed IEX (conta paper) | :5174 | :8001 | `.env.acoes` | `scripts\iniciar_acoes.bat` |
| câmbio | OANDA v20 (conta demo/practice) | :5175 | :8002 | `.env.cambio` | `scripts\iniciar_cambio.bat` |

- Ações: `AAPL/USD` etc., fração a partir de US$ 1, só no pregão regular
  (9h30-16h de Nova York). Entradas limitadas a 15h-19h UTC para não dormir posicionado.
- Câmbio: pares com o dólar na frente entram invertidos (`JPY/USD` = vender USD/JPY),
  para a banca ficar em dólar. Custo = spread; sem alavancagem.
- Chaves só em `.env.acoes` / `.env.cambio` (ignorados pelo git).

Teste histórico sem conta (candles de 1 min do Yahoo, ~30 dias):

```bash
python -m engine.sim.market_history --market acoes     # ou --market cambio
ENV_FILE=.env.acoes.example python -m engine.sim.backtest --no-download --data-dir data/replay_mercados
```

## Variáveis de ambiente

Todas em `.env.example`. Valores padrão = configuração confirmada para banca baixa.

### Modo e travas

| variável | padrão | descrição |
|---|---|---|
| `DRY_RUN` | `true` | `true` = paper trading. Nunca envia ordem real. |
| `LIVE_TRADING` | `false` | só tem efeito com `DRY_RUN=false` |
| `LIVE_CONFIRM_TOKEN` | vazio | para LIVE precisa ser exatamente `I_UNDERSTAND_REAL_MONEY_RISK`; senão o processo **não inicia** |
| `KILL_RESUME_TOKEN` | `change-me` | exigido em `POST /risk/resume`. Com o valor padrão o resume fica bloqueado. |

Modo LIVE = `DRY_RUN=false` **e** `LIVE_TRADING=true` **e** token correto **e** chaves da Binance presentes. Qualquer falta → PAPER ou erro na inicialização.

### Mercado e simulador

| variável | padrão | descrição |
|---|---|---|
| `EXCHANGE` / `MARKET_TYPE` | `binance` / `spot` | |
| `SYMBOLS` | `BTC/USDT,ETH/USDT,SOL/USDT,SUI/USDT` | lista separada por vírgula |
| `DATA_SOURCE` | `live` | `live` \| `replay` \| `synthetic` |
| `REPLAY_PATH` | `data/replay` | pasta do histórico |
| `REPLAY_SPEED` | `10` | 1 = tempo real; 0 = sem espera |

### Capital e risco

| variável | padrão | descrição |
|---|---|---|
| `PAPER_STARTING_CAPITAL` | `100` | USDT |
| `COMPOUNDING` | `true` | tamanho das ordens segue o equity atual |
| `MAX_POSITION_PCT` | `0.20` | máx. 20% do equity por posição |
| `MAX_DAILY_LOSS_PCT` | `0.03` | kill switch em −3% no dia (UTC) |
| `MAX_SLIPPAGE_BPS` | `10` | ordem bloqueada se slippage estimado > 0,10% |
| `EDGE_COST_MULTIPLIER` | `2.0` | edge precisa cobrir 2× os custos (mín. aceito: 1.0) |
| `MIN_NOTIONAL_USD` | `10` | mínimo de ordem da Binance Spot |
| `TAKER_FEE_BPS` / `MAKER_FEE_BPS` | `10` / `10` | 0,10% (7,5 bps pagando com BNB) |
| `HEDGE_ENABLED` | `false` | módulo pronto, desligado (spot sem alavancagem) |
| `SESSION_FILTER_ENABLED` | `false` | liga filtro de horário |
| `SESSION_HOURS_UTC` | `07-11,13-17` | janelas UTC (Londres, Nova York) |

### Infra

| variável | padrão | descrição |
|---|---|---|
| `REDIS_URL` | `redis://redis:6379/0` | |
| `DATABASE_URL` | `postgresql://coin:coin@timescale:5432/coin` | |
| `POSTGRES_USER/PASSWORD/DB` | `coin` | credenciais do container Timescale |
| `WS_MAX_HZ` | `10` | máx. de `tick` por símbolo por segundo no WS |
| `VITE_API_URL` / `VITE_WS_URL` | `http://localhost:8000` / `ws://localhost:8000/ws` | usadas no build do dashboard |
| `BINANCE_API_KEY/SECRET` | vazio | **deixe vazio em paper.** Nunca commite `.env`. |

## Fórmulas dos indicadores

Notação: $b_t, a_t$ = melhor bid/ask; $q^b_t, q^a_t$ = quantidades no topo; bps = $10^{-4}$.

### Microprice (observação do filtro)

$$
\text{mid}_t = \tfrac{1}{2}(b_t + a_t), \qquad
z_t = \text{micro}_t = \frac{a_t\,q^b_t + b_t\,q^a_t}{q^b_t + q^a_t}
$$

Desloca o mid para o lado com menos liquidez (onde o preço tende a ir).

### Filtro de Kalman (nível local)

Estado $x_t$ = preço justo; $x_t = x_{t-1} + w_t$, $w_t \sim N(0,Q)$; $z_t = x_t + v_t$, $v_t \sim N(0,R)$.

$$
\begin{aligned}
\hat x_{t|t-1} &= \hat x_{t-1}, & P_{t|t-1} &= P_{t-1} + Q \\
y_t &= z_t - \hat x_{t|t-1}, & S_t &= P_{t|t-1} + R \\
K_t &= P_{t|t-1} / S_t, & \hat x_t &= \hat x_{t|t-1} + K_t\,y_t,\quad P_t = (1-K_t)P_{t|t-1}
\end{aligned}
$$

Inovação padronizada $\tilde y_t = y_t/\sqrt{S_t}$ (deve ser ≈ ruído branco N(0,1); o painel mostra a ACF).
Variante nível+tendência: estado $[x_t, \dot x_t]$, $F=\begin{bmatrix}1&\Delta t\\0&1\end{bmatrix}$, $H=[1\;0]$.
$Q$ e $R$ podem ser ajustados online pela variância das inovações.

### Autocorrelação das inovações (ACF)

$$
\rho_k = \frac{\sum_{t}(\tilde y_t-\bar y)(\tilde y_{t-k}-\bar y)}{\sum_t(\tilde y_t-\bar y)^2},
\qquad \text{banda } \pm 1{,}96/\sqrt{N}
$$

### Edge (vantagem do modelo sobre o livro)

$$
\text{Edge}^{buy}_t = \frac{\hat x_t - a_t}{a_t}\cdot 10^4, \qquad
\text{Edge}^{sell}_t = \frac{b_t - \hat x_t}{b_t}\cdot 10^4 \quad\text{(bps)}
$$

### Custo e trava de taxa

Custo round-trip (entrada + saída, ordens taker):

$$
C = 2\cdot \text{fee}_{taker} + \widehat{\text{slip}}_{in} + \widehat{\text{slip}}_{out}
$$

Abre posição apenas se

$$
\text{Edge} \;\ge\; \text{EDGE\_COST\_MULTIPLIER}\cdot C \quad(=2C)
$$

Ex.: fee 10 bps e slippage 2 bps por perna → $C=24$ bps → edge mínimo **48 bps**.
Com BNB (7,5 bps) → $C=19$ → mínimo 38 bps.

### Slippage estimado (caminhando o livro)

Para comprar notional $N$: consome níveis $(p_i, q_i)$ do ask até completar $N$;
$\bar p = \sum p_i q_i^{usado} / \sum q_i^{usado}$ e

$$
\text{slip}_{bps} = \frac{\bar p - a_t}{a_t}\cdot 10^4 \le \text{MAX\_SLIPPAGE\_BPS}
$$

### VWAP

$$
\text{VWAP} = \frac{\sum_i p_i\,q_i}{\sum_i q_i}
$$

(por janela de mercado, e também VWAP das próprias execuções por ativo/lado).

### Tamanho da ordem com compounding

$$
N = \min\big(\text{MAX\_POSITION\_PCT}\cdot E_t - \text{exposição}_s,\; \text{caixa}\big),
\qquad N \ge \text{MIN\_NOTIONAL\_USD}
$$

$E_t$ = equity atual (com `COMPOUNDING=false`, usa o capital inicial). Com 100 USDT:
máx. 20 USDT por ativo, então cabe no máximo 1 ordem de 10–20 USDT por par.
Se $N < 10$, a ordem é descartada (registrado no Decision Trace).

### Inventário (skew estilo Avellaneda–Stoikov)

Preço de reserva $r_t = \hat x_t - q_t\,\gamma\,\sigma^2\,(T-t)$, onde $q_t$ é o inventário
normalizado, $\gamma$ a aversão a risco e $\sigma^2$ a variância do preço. Na prática o
limiar de compra sobe e o de venda cai à medida que o inventário cresce:
`inventory_skew_bps` = $\kappa \cdot (\text{exposição}/\text{limite})$.

### PnL e métricas da carteira

- Realizado (custo médio): na venda de $q$, $\text{PnL} = q\,(p_{venda} - \bar p_{compra}) - \text{fees}$
- Não realizado: $q\,(p_{mark} - \bar p)$, com $p_{mark}$ = mid
- Win rate = trades com PnL > 0 / trades fechados
- Média e mediana do PnL por trade fechado; Trades/hora = fills / horas em operação
- PnL diário % = $(E_t - E_{00{:}00\,UTC}) / E_{00{:}00\,UTC}$ → kill switch se $\le -3\%$
- **% Matched Inventory** = $\sum_s \min(Q^{buy}_s, Q^{sell}_s) / \sum_s Q^{buy}_s$ (volume comprado já zerado por vendas)
- **% Position Imbalance** = $\big|\sum_s N^{long}_s - \sum_s N^{zerado}_s\big| / E_t$; em spot sem short equivale à exposição aberta líquida sobre o equity
- **Payoff Bowtie**: distribuição de PnL por trade separada por lado/exposição (assimetria ganho × perda)
- **Inventory Phase Portrait**: trajetória $(q_t, \Delta q_t)$ do inventário líquido

### Hedge dinâmico (desligado)

Razão de hedge por regressão $\beta = \text{Cov}(r_s, r_h)/\text{Var}(r_h)$; posição de hedge $= -\beta\cdot N_s$.
Exige mercado de derivativos ou venda a descoberto, por isso fica `HEDGE_ENABLED=false` no spot.

## Checklist de segurança antes de capital real

Não troque `DRY_RUN` para `false` antes de marcar **todos** os itens.

**Validação da estratégia**
- [ ] Pelo menos 2–4 semanas de paper trading ao vivo (`DATA_SOURCE=live`), 24/7, sem intervenção
- [ ] PnL líquido positivo **depois** de taxas e slippage simulados, em mais de um regime de mercado
- [ ] Slippage real observado no paper ≤ `MAX_SLIPPAGE_BPS` na mediana e no p95
- [ ] Inovações do Kalman sem autocorrelação relevante (ACF dentro da banda)
- [ ] Kill switch disparou e bloqueou ordens em teste forçado (simule perda > 3%)
- [ ] `POST /risk/kill` para tudo em menos de 1 s; `/risk/resume` exige token

**Conta e chaves**
- [ ] Subconta dedicada na Binance só com o capital do bot
- [ ] Chave de API **sem permissão de saque**, só Spot Trading
- [ ] Chave com **restrição de IP** para o servidor do bot
- [ ] Chaves só no `.env` (fora do git) ou num gerenciador de segredos; `.env` com `chmod 600`
- [ ] 2FA ativo na conta

**Configuração**
- [ ] `MAX_POSITION_PCT`, `MAX_DAILY_LOSS_PCT`, `MAX_SLIPPAGE_BPS` revisados para o capital real
- [ ] `KILL_RESUME_TOKEN` trocado por um valor forte
- [ ] Taxas reais da sua conta em `TAKER_FEE_BPS`/`MAKER_FEE_BPS` (nível VIP, desconto BNB)
- [ ] Filtros de símbolo da Binance (min notional, step size, tick size) respeitados pelo broker
- [ ] Relógio do servidor sincronizado (NTP); a Binance rejeita requisições com `recvWindow` estourado

**Operação**
- [ ] Começar com o mínimo (ex. 20–50 USDT) por 1 semana e comparar com o paper em paralelo
- [ ] Alertas configurados (kill switch, desconexão do WS, erro de ordem)
- [ ] Plano de desligamento: `docker compose stop engine` + cancelar ordens abertas na Binance
- [ ] Só então: `DRY_RUN=false`, `LIVE_TRADING=true`, `LIVE_CONFIRM_TOKEN=I_UNDERSTAND_REAL_MONEY_RISK`

> Aviso honesto: com 100 USDT e 0,10% de taxa por perna, o custo round-trip é ~0,2%
> antes do slippage. A trava de 2× custos filtra a maioria dos sinais; espere poucas
> operações por dia. Trading envolve risco de perda total; isto não é recomendação de investimento.

## Testes

```bash
make setup
make test        # ou: .venv/bin/pytest -q
```

Cobrem: travas de configuração, parsing do histórico (ms/µs), replay multi-ativo
ordenado, klines → trades, fonte sintética, parser do WS da Binance, throttle,
envelope WS e a API (health, kill/resume, fan-out filtrado no `/ws`, snapshot).
