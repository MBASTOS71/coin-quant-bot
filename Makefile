.PHONY: setup env up down logs test sim history replay backtest local

PY ?= python3
VENV ?= .venv

setup:            ## cria venv local com deps de dev
	$(PY) -m venv $(VENV) && $(VENV)/bin/pip install -r requirements-dev.txt

env:              ## cria .env a partir do exemplo (não sobrescreve)
	@test -f .env || cp .env.example .env && echo ".env pronto (DRY_RUN=true)"

up: env           ## sobe stack completa (paper, dados ao vivo)
	docker compose up --build -d

down:
	docker compose down

logs:
	docker compose logs -f engine api

test:
	$(VENV)/bin/pytest -q

sim: env          ## stack com mercado sintético offline (sem rede)
	DATA_SOURCE=synthetic REPLAY_SPEED=1 docker compose up --build -d

history:          ## baixa 1 dia de aggTrades públicos (Binance) p/ data/replay
	$(VENV)/bin/python -m engine.sim.history --days 1 --kind aggTrades

replay: env       ## stack em replay histórico (10x)
	DATA_SOURCE=replay REPLAY_SPEED=10 docker compose up --build -d

backtest:         ## backtest em segundos: 3 dias recentes, banca 100 USDT, taxa 0,10%
	$(VENV)/bin/python -m engine.sim.backtest

local:            ## sem Docker: engine + API num processo (fakeredis, só PAPER); dashboard: cd frontend && npx vite
	$(VENV)/bin/python -m scripts.run_local
