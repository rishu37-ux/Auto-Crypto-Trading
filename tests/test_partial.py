"""Feature 3: partial booking at TP1."""
import asyncio

import pytest

from app.brokers.paper import PaperBroker
from app.engine import Engine
from app.memory import BrainMemory


async def setup(protective=False, **kw):
    b = PaperBroker({"BTCUSDT": 98}, protective=protective)
    e = Engine(BrainMemory(":memory:"), b, 0)
    kw.setdefault("tp1", 110)
    kw.setdefault("tp1_pct", 50)
    pid = (await e.create_plan("BTCUSDT", "BUY", 100, 95, 120, 2, **kw))["id"]
    return e, b, pid


async def walk(e, b, prices):
    for p in prices:
        b.set_price("BTCUSDT", p)
        await e.tick()


@pytest.mark.parametrize("protective", [False, True])
def test_tp1_then_target(protective):
    async def t():
        e, b, pid = await setup(protective)
        await walk(e, b, [100, 110])
        tr = e.m.open_trade_for(pid)
        assert tr["tp1_done"] == 1 and tr["qty_open"] == 1 and tr["current_sl"] == 100
        assert tr["realized_pnl"] == pytest.approx(10)
        await walk(e, b, [120])
        tr = e.m.trades_for(pid)[0]
        assert tr["outcome"] == "TARGET" and tr["pnl"] == pytest.approx(10 + 20)
        assert e.m.get_plan(pid)["status"] == "CLOSED"
        assert b.pending == {}
    asyncio.run(t())


@pytest.mark.parametrize("protective", [False, True])
def test_tp1_then_breakeven_is_partial_win_and_closes(protective):
    async def t():
        e, b, pid = await setup(protective)
        await walk(e, b, [100, 110, 100])
        tr = e.m.trades_for(pid)[0]
        assert tr["outcome"] == "PARTIAL" and tr["pnl"] == pytest.approx(10)
        assert e.m.get_plan(pid)["status"] == "CLOSED"  # target level mila -> system band
        assert b.pending == {}
    asyncio.run(t())


def test_exchange_sl_qty_reduced_after_tp1():
    async def t():
        e, b, pid = await setup(True)
        await walk(e, b, [100])
        assert sorted(o["qty"] for o in b.pending.values()) == [1, 1, 2]  # TP1 1, TP 1, SL 2
        await walk(e, b, [110])
        sl = b.pending[e.m.open_trade_for(pid)["sl_order_id"]]
        assert sl["qty"] == 1 and sl["price"] == 100
    asyncio.run(t())


def test_gap_through_target_books_both():
    async def t():
        e, b, pid = await setup(True)
        await walk(e, b, [100, 125])
        tr = e.m.trades_for(pid)[0]
        assert tr["outcome"] == "TARGET" and tr["pnl"] == pytest.approx(10 + 20)
    asyncio.run(t())


def test_sl_before_tp1_is_normal_stoploss():
    async def t():
        e, b, pid = await setup()
        await walk(e, b, [100, 95])
        tr = e.m.trades_for(pid)[0]
        assert tr["outcome"] == "STOPLOSS" and tr["pnl"] == pytest.approx(-10)
        assert e.m.get_plan(pid)["status"] == "ARMED"
    asyncio.run(t())


def test_tp1_validation():
    async def t():
        with pytest.raises(ValueError):
            await setup(tp1=125)
        with pytest.raises(ValueError):
            await setup(tp1_pct=100)
    asyncio.run(t())
