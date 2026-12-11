"""Roda engine + API num único processo, sem Docker, Redis ou Postgres.

Uso (na raiz do projeto, com a venv ativa):

    python -m scripts.run_local            # dados ao vivo da Binance, PAPER
    DATA_SOURCE=synthetic python -m scripts.run_local   # mercado sintético offline

O Redis é substituído por um fakeredis em memória compartilhado entre engine e
API (pub/sub incluso). O histórico do Timescale fica desativado. A API sobe em
http://localhost:8000 e o dashboard (npm run dev em frontend/) conecta em
ws://localhost:8000/ws.

Trava de segurança: este lançador recusa iniciar se DRY_RUN não for true.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys

import fakeredis
import redis.asyncio as aioredis


def _load_dotenv(path: str = ".env") -> None:
    """Exporta o .env para os.environ (o conector WS lê BINANCE_WS_URL via os.getenv)."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip())
    except FileNotFoundError:
        pass


# ENV_FILE=.env.acoes / .env.cambio sobe outra instância (outra porta, outro estado)
_load_dotenv(os.environ.get("ENV_FILE", ".env"))
# simulação longa: salva a cada minuto e retoma de onde parou após reiniciar o PC
if not os.environ.get("STATE_PATH"):
    os.environ["STATE_PATH"] = "data/state/paper_state.pkl"

_SERVER = fakeredis.FakeServer()


def _fake_from_url(url, **kw):
    return fakeredis.FakeAsyncRedis(server=_SERVER)


aioredis.from_url = _fake_from_url  # antes de importar engine/backend

import uvicorn  # noqa: E402

from engine.config import get_settings  # noqa: E402
from engine import main as engine_main  # noqa: E402


async def _amain(host: str, port: int) -> None:
    settings = get_settings()
    if not settings.dry_run or settings.is_live:
        sys.exit("run_local: recusado. Este lançador só roda com DRY_RUN=true (paper).")
    from backend.app.main import app

    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="info"))
    engine_task = asyncio.create_task(engine_main.run(settings))
    api_task = asyncio.create_task(server.serve())
    done, pending = await asyncio.wait({engine_task, api_task},
                                       return_when=asyncio.FIRST_COMPLETED)
    for t in pending:
        t.cancel()
    for t in done:
        if t.exception():
            raise t.exception()


def main() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    host = os.environ.get("API_HOST", "127.0.0.1")
    port = int(os.environ.get("API_PORT", "8000"))
    try:
        asyncio.run(_amain(host, port))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
