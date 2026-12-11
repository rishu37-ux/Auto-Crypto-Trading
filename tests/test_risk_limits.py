"""Feature 4: daily max-loss limit + max plans per day."""
import asyncio
import time

import pytest

from app.brokers.paper import PaperBroker
from app.engine import Engine
from app.memory import BrainMemory


def make(**settings):
    b = PaperBroker({"BTCUSDT": 98, "ETHUSDT": 3050})
    return Engine(BrainMemory(":memory:"), b, 0, settings=settings), b


async def walk(e, b, prices, sym="BTCUSDT"):
    for p in prices:
        b.set_price(sym, p)
        await e.tick()


def test_daily_loss_locks_and_stops_everything():
    async def t():
        e, b = make(daily_max_loss="12")
        p1 = (await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1))["id"]
        p2 = (await e.create_plan("ETHUSDT", "SELL", 3000, 3100, 2800, 0.1))["id"]
        await walk(e, b, [100, 95, 100, 95])        # -5, -5 = -10: abhi limit nahi
        assert not e.risk_status()["locked"]
        await walk(e, b, [100, 94])                 # -6 => -16 <= -12: LOCK
        r = e.risk_status()
        assert r["locked"] and r["today_pnl"] == pytest.approx(-16)
        assert e.m.get_plan(p1)["status"] == "CLOSED"     # 3 trades pure
        assert e.m.get_plan(p2)["status"] == "CANCELLED"  # baaki active plan band
        with pytest.raises(ValueError, match="daily loss limit"):
            await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        e.unlock_today()
        await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
    asyncio.run(t())


def test_open_position_squared_off_on_lock():
    async def t():
        e, b = make(daily_max_loss="4")
        p1 = (await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1))["id"]
        p2 = (await e.create_plan("ETHUSDT", "BUY", 3060, 3000, 3200, 1))["id"]
        b.set_price("ETHUSDT", 3060)
        await walk(e, b, [100, 95])                 # BTC -5 -> lock, ETH position open thi
        assert e.m.get_plan(p2)["status"] == "CANCELLED"
        assert e.m.trades_for(p2)[0]["outcome"] == "CANCELLED"
        assert e.m.active_plans() == []
    asyncio.run(t())


def test_limit_off_by_default():
    async def t():
        e, b = make()
        await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        await walk(e, b, [100, 95, 100, 95, 100, 95])
        assert not e.risk_status()["locked"]
    asyncio.run(t())


def test_max_plans_per_day():
    async def t():
        e, b = make(max_plans_per_day="2")
        await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        await e.create_plan("ETHUSDT", "SELL", 3000, 3100, 2800, 1)
        with pytest.raises(ValueError, match="max 2 plans"):
            await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
    asyncio.run(t())


def test_day_starts_at_0530_ist():
    ts = 1797000000  # kisi bhi waqt
    start = Engine.day_start(ts)
    ist = time.gmtime(start + 5.5 * 3600)
    assert (ist.tm_hour, ist.tm_min) == (5, 30)
    assert 0 <= ts - start < 86400
