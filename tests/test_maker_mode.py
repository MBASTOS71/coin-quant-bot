"""Modo maker (ORDER_MODE=maker): entrada vira LIMIT_MAKER no melhor bid."""
from tests.test_pipeline import FakeBus, T0, Ev, book, clean_settings, feed, make  # noqa: F401


async def test_maker_entry_posts_limit_and_expires_without_fill(clean_settings):
    s = clean_settings.model_copy(update={"order_mode": "maker", "maker_timeout_s": 5.0})
    bus = FakeBus()
    p = make(s, bus)
    await feed(p, 900, 3.0)  # mercado subindo: o bid nunca é alcançado
    orders = [m[1] for m in bus.msgs if m[0] == "order"]
    assert orders and orders[0].type.value == "LIMIT_MAKER"
    # nenhuma ordem fica pendurada além do prazo
    assert not p._maker_open or all(dl > p.now_ms for _, dl in p._maker_open.values())


async def test_maker_entry_fills_as_maker_when_market_comes_back(clean_settings):
    s = clean_settings.model_copy(update={"order_mode": "maker", "maker_timeout_s": 60.0})
    bus = FakeBus()
    p = make(s, bus)
    last = await feed(p, 900, 3.0)
    assert p._maker_open, "pré-condição: entrada maker aberta"
    # o mercado volta: o ask cai abaixo do bid da ordem -> executa como maker
    ts = p.now_ms
    for i in range(1, 30):
        await p.on_event(Ev("book", book(ts + i * 1000, last * (1 - 0.0005 * i))))
    fills = [m[1] for m in bus.msgs if m[0] == "fill"]
    assert fills and fills[0].side.value == "BUY" and fills[0].is_maker
    assert p.strategy.portfolio.cash == p.portfolio.cash or abs(p.strategy.portfolio.cash - p.portfolio.cash) < 1e-6
