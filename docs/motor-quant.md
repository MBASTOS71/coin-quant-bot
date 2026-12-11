# Motor quantitativo: fórmulas e uso

Código: `engine/models/`, `engine/strategy/continuous.py`, `engine/trace/decision_trace.py`,
backtest em `engine/backtest/`. Tudo é paper: o motor só gera `OrderIntent`; o
gerenciador de risco e o paper broker decidem a execução.

## 1. Microprice (L2)

Volumes ponderados nos N=5 primeiros níveis com decaimento 0,5 por nível:

    Vb = Σ_k 0.5^k · qty_bid_k      Va = Σ_k 0.5^k · qty_ask_k
    I  = Vb / (Vb + Va)
    microprice = I · ask + (1 − I) · bid

## 2. Filtro de Kalman (local-linear-trend em log-preço)

    estado   x_t = [nível, slope]       y_t = log(microprice_t)
    x_t = F x_{t−1} + w,  F = [[1, Δt], [0, 1]],  w ~ N(0, q_scale · Q(Δt))
    y_t = [1, 0] x_t + v,  v ~ N(0, R_t),  R_t = r_floor + 0.25 · (meio-spread/mid)²

    inovação        ν_t = y_t − ŷ_t|t−1
    S_t             = P_pred[0,0] + R_t
    inov. padroniz. z_t = ν_t / √S_t        (deve ser ~N(0,1), ACF ≈ 0)
    ganho           K_t = P_pred[:,0] / S_t
    fair            = exp(nível)
    fair_h          = exp(nível + clip(slope · H, ±150 bps)),  H = 120 s

`q_scale` se ajusta online: EWMA de z² > 1 aumenta Q (modelo lento demais), < 1 reduz.
A ACF das inovações (lags 1..20) é o diagnóstico do módulo Kalman do dashboard.

## 3. Skew de inventário (Avellaneda-Stoikov, horizonte fixo)

    q = posição / posição máxima (0..1, spot long-only)
    skew_bps = −q · γ · σ² · τ · 1e4     (γ = 0,5; τ = 3600 s; |skew| ≤ 25 bps)
    fair_decisão = fair_h · (1 + skew_bps / 1e4)

σ² = EWMA da variância de log-retorno por segundo do microprice.

## 4. Edge e trava de custo

    edge_buy  = (fair − best_ask) / best_ask · 1e4
    edge_sell = (best_bid − fair) / best_bid · 1e4
    slippage  = |VWAP de execução caminhando no livro − melhor preço| / melhor preço · 1e4
    custo (entrada, ida+volta) = 2 · TAKER_FEE_BPS + 2 · slippage
    custo (saída por modelo, uma perna) = TAKER_FEE_BPS + slippage
    passa se: edge ≥ EDGE_COST_MULTIPLIER · custo  e  slippage ≤ MAX_SLIPPAGE_BPS
              e  notional ≥ MIN_NOTIONAL_USD

Com as taxas padrão (10 bps), uma entrada exige edge ≥ 40 bps. No `Signal` do
contrato, `cost_bps` e `threshold_bps` carregam esse custo de ida+volta.

## 5. Regras de entrada e saída

Entrada BUY: todas as checagens passam (`warmup`, `kill_switch`, `session_filter`,
`cooldown`, `min_notional`, `max_position_pct`, `max_slippage_bps`, `edge>=Nx_cost`).
Tamanho = `MAX_POSITION_PCT · equity` (compounding), limitado pelo caixa.

Saída SELL, a primeira que ocorrer: kill switch diário (FLATTEN), take-profit
líquido (60 bps), stop-loss líquido (80 bps), reversão do modelo
(`edge_sell` passa a trava de uma perna e o trade está no lucro) ou 4 h na posição.

Kill switch diário: equity ≤ (1 − MAX_DAILY_LOSS_PCT) · equity às 00:00 UTC →
liquida e bloqueia entradas até a virada do dia. O kill global (`coin:kill`)
entra por `ContinuousStrategy.set_external_kill(True)`.

## 6. Métricas

- PnL por trade = venda − taxa − qty · custo médio (custo médio inclui taxa de compra)
- Média, mediana, win rate, trades/h, profit factor: `PerformanceTracker.summary()`
- Matched Inventory = qty vendida pareada / qty comprada (em USDT de custo), fração 0..1
- Position Imbalance = (maior − menor exposição entre ativos) / exposição total, fração 0..1
- No `Portfolio` publicado, `win_rate`, `matched_inventory_pct` e `position_imbalance_pct` são frações 0..1
- Payoff Bowtie: retorno líquido do trade (bps) vs. movimento do subjacente durante
  a posição (bps), com bandas p10/p50/p90 por faixa (`payoff_bowtie()`)

## 7. Integração (para runner / backend)

```python
strat = ContinuousStrategy(StrategyConfig.from_settings())
intent = strat.on_book(order_book_l2)          # a cada update de book
strat.on_trade(symbol, ts_ms, price, qty)      # aggTrades (VWAP)
strat.on_fill(symbol, side, qty, price, ts_ms) # quando o paper broker executar
strat.on_reject(symbol, ts_ms, motivo)         # se o risco/broker recusar
bus: strat.kalman_state(s) -> "kalman", strat.signal(s) -> "signal",
     strat.portfolio_schema() -> "portfolio", trace.subscribe(...) -> "trace"
strat.analytics()  # bowtie, ACF, VWAP, hedge (fora do contrato v1)
```

## 8. Backtest rápido

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m engine.backtest.run --hours 6 --seed 7              # sintético com regimes de tendência
python -m engine.backtest.run --hours 6 --trend-bps-s 0       # passeio aleatório: deve ficar parado
python -m engine.backtest.run --csv data/replay/book.csv      # ts,symbol,bid,bid_qty,ask,ask_qty
pytest -q
```

O gerador sintético tem tendências persistentes de propósito, então o lucro dele
não prevê nada sobre o mercado real. O que ele mostra é que o pipeline e as
travas funcionam, e que sem tendência (`--trend-bps-s 0`) o motor não opera.
