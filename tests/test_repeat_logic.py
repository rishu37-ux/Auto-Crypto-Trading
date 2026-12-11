import asyncio

import pytest

from app.brokers.paper import PaperBroker
from app.engine import Engine
from app.memory import BrainMemory


def run(coro):
    return asyncio.run(coro)


async def make(side="BUY", entry=100.0, sl=95.0, tp=110.0, start=98.0):
    broker = PaperBroker({"BTCUSDT": start})
    eng = Engine(BrainMemory(":memory:"), broker, 0)
    plan = await eng.create_plan("BTCUSDT", side, entry, sl, tp, 1.0)
    return eng, broker, plan["id"]


async def walk(eng, broker, prices):
    for p in prices:
        broker.set_price("BTCUSDT", p)
        await eng.tick()


def outcomes(eng, pid):
    return [t["outcome"] for t in eng.m.trades_for(pid)]


def test_first_trade_target_closes():
    async def t():
        eng, b, pid = await make()
        await walk(eng, b, [99, 100, 105, 110])
        assert outcomes(eng, pid) == ["TARGET"]
        assert eng.m.get_plan(pid)["status"] == "CLOSED"
    run(t())


def test_sl_then_target_closes_after_two():
    async def t():
        eng, b, pid = await make()
        await walk(eng, b, [100, 95, 98, 100, 110, 100, 95])
        assert outcomes(eng, pid) == ["STOPLOSS", "TARGET"]
        assert eng.m.get_plan(pid)["status"] == "CLOSED"
    run(t())


def test_two_sl_then_third_and_stop():
    async def t():
        eng, b, pid = await make()
        await walk(eng, b, [100, 95, 100, 95, 100, 95, 100, 95, 100])
        assert outcomes(eng, pid) == ["STOPLOSS", "STOPLOSS", "STOPLOSS"]
        p = eng.m.get_plan(pid)
        assert p["status"] == "CLOSED" and p["trades_done"] == 3
        assert len(b.orders) == 6  # 3 entries + 3 exits, no 4th trade
    run(t())


def test_third_trade_target():
    async def t():
        eng, b, pid = await make()
        await walk(eng, b, [100, 95, 100, 95, 100, 110])
        assert outcomes(eng, pid) == ["STOPLOSS", "STOPLOSS", "TARGET"]
    run(t())


def test_sell_side():
    async def t():
        eng, b, pid = await make("SELL", 100, 105, 90, start=102)
        await walk(eng, b, [101, 100, 105, 100, 90])
        assert outcomes(eng, pid) == ["STOPLOSS", "TARGET"]
        assert sum(t["pnl"] for t in eng.m.trades_for(pid)) == pytest.approx(-5 + 10)
    run(t())


def test_invalid_inputs_rejected():
    async def t():
        with pytest.raises(ValueError):
            await make("BUY", 100, 105, 110)  # SL above entry
    run(t())


def test_cancel_squares_off():
    async def t():
        eng, b, pid = await make()
        await walk(eng, b, [100])
        await eng.cancel_plan(pid)
        assert eng.m.get_plan(pid)["status"] == "CANCELLED"
        assert b.orders[-1]["side"] == "SELL"
    run(t())
