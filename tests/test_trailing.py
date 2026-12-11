"""Feature 2: breakeven + trailing stoploss."""
import asyncio

import pytest

from app.brokers.paper import PaperBroker
from app.engine import Engine
from app.memory import BrainMemory


async def setup(protective=False, side="BUY", **kw):
    b = PaperBroker({"BTCUSDT": 98 if side == "BUY" else 102}, protective=protective)
    e = Engine(BrainMemory(":memory:"), b, 0)
    if side == "BUY":
        pid = (await e.create_plan("BTCUSDT", "BUY", 100, 95, 120, 1, **kw))["id"]
    else:
        pid = (await e.create_plan("BTCUSDT", "SELL", 100, 105, 80, 1, **kw))["id"]
    return e, b, pid


async def walk(e, b, prices):
    for p in prices:
        b.set_price("BTCUSDT", p)
        await e.tick()


def test_breakeven_moves_sl_to_entry_and_repeats():
    async def t():
        e, b, pid = await setup(breakeven_r=1)
        await walk(e, b, [100, 104])               # 0.8R: abhi nahi
        assert e.m.open_trade_for(pid)["current_sl"] == 95
        await walk(e, b, [105])                    # 1R: SL -> 100
        assert e.m.open_trade_for(pid)["current_sl"] == 100
        await walk(e, b, [100])                    # breakeven hit
        tr = e.m.trades_for(pid)[0]
        assert tr["outcome"] == "TRAILING" and tr["pnl"] == pytest.approx(0)
        assert e.m.get_plan(pid)["status"] == "ARMED"  # SL rule: repeat
    asyncio.run(t())


def test_trailing_follows_best_price_only_forward():
    async def t():
        e, b, pid = await setup(trail_r=1)          # R = 5
        await walk(e, b, [100, 108])
        assert e.m.open_trade_for(pid)["current_sl"] == 103
        await walk(e, b, [106])                    # neeche aaya: SL nahi girta
        assert e.m.open_trade_for(pid)["current_sl"] == 103
        await walk(e, b, [112, 107])               # SL 107 -> hit
        tr = e.m.trades_for(pid)[0]
        assert tr["outcome"] == "TRAILING" and tr["pnl"] == pytest.approx(7)
    asyncio.run(t())


def test_sell_side_trailing():
    async def t():
        e, b, pid = await setup(side="SELL", trail_r=1)  # R = 5
        await walk(e, b, [100, 92])
        assert e.m.open_trade_for(pid)["current_sl"] == 97
        await walk(e, b, [97])
        assert e.m.trades_for(pid)[0]["pnl"] == pytest.approx(3)
    asyncio.run(t())


def test_exchange_stop_order_is_moved():
    async def t():
        e, b, pid = await setup(protective=True, breakeven_r=1)
        await walk(e, b, [100])
        old = e.m.open_trade_for(pid)["sl_order_id"]
        await walk(e, b, [105])
        tr = e.m.open_trade_for(pid)
        assert tr["sl_order_id"] != old and old not in b.pending
        assert b.pending[tr["sl_order_id"]]["price"] == 100
        b.set_price("BTCUSDT", 99)                 # exchange naya SL fill karta hai
        await e.tick()
        tr = e.m.trades_for(pid)[0]
        assert tr["outcome"] == "TRAILING" and b.pending == {}
    asyncio.run(t())


def test_no_trailing_without_settings():
    async def t():
        e, b, pid = await setup()
        await walk(e, b, [100, 115, 96])
        assert e.m.open_trade_for(pid)["current_sl"] == 95
    asyncio.run(t())


def test_invalid_trailing_rejected():
    async def t():
        with pytest.raises(ValueError):
            await setup(trail_r=-1)
    asyncio.run(t())
