import asyncio
import json

import fakeredis.aioredis
import pytest
from fastapi.testclient import TestClient

import backend.app.main as api
from engine.bus import Bus


@pytest.fixture
def client(monkeypatch):
    fake = fakeredis.aioredis.FakeRedis()
    monkeypatch.setattr(api.aioredis, "from_url", lambda *_a, **_k: fake)
    with TestClient(api.app) as c:
        c.fake = fake
        yield c


def test_health_and_config(client):
    h = client.get("/health").json()
    assert h["mode"] == "PAPER" and h["dry_run"] is True and h["redis"] is True
    assert "binance_api_secret" not in client.get("/config").json()


def test_kill_and_resume_requires_token(client):
    assert client.post("/risk/kill", json={"reason": "teste"}).json()["kill_switch"]
    assert client.post("/risk/resume", json={"token": "x"}).status_code == 403


def test_ws_hello_and_fanout(client):
    with client.websocket_connect("/ws?symbols=BTC/USDT") as ws:
        hello = json.loads(ws.receive_text())
        assert hello["topic"] == "hello" and hello["data"]["mode"] == "PAPER"

        async def pub():
            bus = Bus(client.fake)
            await bus.publish("fill", {"ts": 1, "symbol": "SOL/USDT"})  # filtrado
            await bus.publish("fill", {"ts": 2, "symbol": "BTC/USDT"})

        client.portal.call(pub)
        msg = json.loads(ws.receive_text())
        assert msg["topic"] == "fill" and msg["symbol"] == "BTC/USDT"
    snap = client.get("/snapshot").json()
    assert "BTC/USDT" in snap["last"]["fill"]
