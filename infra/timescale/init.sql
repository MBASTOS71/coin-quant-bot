-- Schema de persistência (espelha engine/schemas.py). Executado 1x no primeiro boot.
CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS fills (
  ts            TIMESTAMPTZ NOT NULL,
  order_id      TEXT NOT NULL,
  symbol        TEXT NOT NULL,
  side          TEXT NOT NULL,
  price         DOUBLE PRECISION NOT NULL,
  qty           DOUBLE PRECISION NOT NULL,
  notional_usd  DOUBLE PRECISION NOT NULL,
  fee_usd       DOUBLE PRECISION NOT NULL,
  slippage_bps  DOUBLE PRECISION,
  latency_ms    DOUBLE PRECISION,
  is_maker      BOOLEAN,
  mode          TEXT NOT NULL,
  kind          TEXT NOT NULL,
  realized_pnl_usd DOUBLE PRECISION
);
SELECT create_hypertable('fills', 'ts', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS fills_symbol_ts ON fills (symbol, ts DESC);

CREATE TABLE IF NOT EXISTS orders (
  ts           TIMESTAMPTZ NOT NULL,
  id           TEXT NOT NULL,
  symbol       TEXT NOT NULL,
  side         TEXT NOT NULL,
  type         TEXT NOT NULL,
  qty          DOUBLE PRECISION NOT NULL,
  price        DOUBLE PRECISION,
  notional_usd DOUBLE PRECISION NOT NULL,
  status       TEXT NOT NULL,
  mode         TEXT NOT NULL,
  reason       TEXT
);
SELECT create_hypertable('orders', 'ts', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS decision_trace (
  ts            TIMESTAMPTZ NOT NULL,
  id            TEXT NOT NULL,
  symbol        TEXT NOT NULL,
  action        TEXT NOT NULL,
  message       TEXT NOT NULL,
  fair_price    DOUBLE PRECISION,
  best_bid      DOUBLE PRECISION,
  best_ask      DOUBLE PRECISION,
  edge_bps      DOUBLE PRECISION,
  threshold_bps DOUBLE PRECISION,
  inventory_qty DOUBLE PRECISION,
  checks        JSONB,
  order_id      TEXT
);
SELECT create_hypertable('decision_trace', 'ts', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS portfolio_snapshots (
  ts                 TIMESTAMPTZ NOT NULL,
  mode               TEXT NOT NULL,
  equity_usd         DOUBLE PRECISION NOT NULL,
  cash_usd           DOUBLE PRECISION NOT NULL,
  realized_pnl_usd   DOUBLE PRECISION NOT NULL,
  unrealized_pnl_usd DOUBLE PRECISION NOT NULL,
  payload            JSONB
);
SELECT create_hypertable('portfolio_snapshots', 'ts', if_not_exists => TRUE);

-- Retenção: trace detalhado por 30 dias.
SELECT add_retention_policy('decision_trace', INTERVAL '30 days', if_not_exists => TRUE);
