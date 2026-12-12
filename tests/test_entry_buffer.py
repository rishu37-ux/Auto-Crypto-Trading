"""Stop-limit entry points buffer, INR pair conversion, entry-to-entry cooldown."""
import asyncio
import time

import pytest

from app.broker_config import BrokerConfig
from app.brokers.paper import PaperBroker
from app.engine import Engine
from app.memory import BrainMemory

PTS = {"entry_order_type": "stop_limit", "entry_offset_unit": "pts", "stop_trigger_offset": "10",
       "stop_limit_offset": "30"}


def make(prices, **s):
    m = BrainMemory(":memory:")
    b = PaperBroker(prices)
    return Engine(m, b, 0, settings={**PTS, **s}), b, m


def test_buy_breakout_stop_limit_points():
    async def t():
        e, b, m = make({"BTCUSDT": 64800.0})
        p = await e.create_plan("BTCUSDT", "BUY", 65000, 64800, 66000, 0.01)
        await e.tick()
        o = list(b.pending.values())[0]
        assert (o["kind"], o["price"], o["limit"]) == ("STOP_LIMIT", 65010, 65030)   # trigger +10, limit +30
        b.set_price("BTCUSDT", 65015)       # trigger hua, limit ke andar = bhar gaya
        await e.tick()
        assert m.get_plan(p["id"])["status"] == "IN_TRADE"
    asyncio.run(t())


def test_sell_breakdown_mirrors_points():
    async def t():
        e, b, m = make({"BTCUSDT": 65200.0}, stop_limit_offset="35")
        await e.create_plan("BTCUSDT", "SELL", 65000, 65200, 64000, 0.01)
        await e.tick()
        o = list(b.pending.values())[0]
        assert (o["price"], o["limit"]) == (64990, 64965)                      # trigger -10, limit -35
    asyncio.run(t())


def test_inr_pair_uses_live_implied_rate():
    async def t():
        # BTCINR 62,82,250 / BTCUSDT 65,000 = 96.65 INR per USDT
        e, b, m = make({"BTCUSDT": 65000.0, "BTCINR": 6282250.0})
        await e.create_plan("BTCINR", "BUY", 6300000, 6280000, 6400000, 0.01)
        await e.tick()
        o = list(b.pending.values())[0]
        assert o["price"] == pytest.approx(6300000 + 10 * 96.65) and o["limit"] == pytest.approx(6300000 + 30 * 96.65)
        assert m.kv_get("usdt_inr_implied") == pytest.approx(96.65)
    asyncio.run(t())


def test_pct_mode_keeps_old_behaviour():
    async def t():
        e, b, m = make({"BTCUSDT": 98.0}, entry_offset_unit="pct", limit_buffer_pct="0.1")
        await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        await e.tick()
        o = list(b.pending.values())[0]
        assert o["price"] == 100 and o["limit"] == pytest.approx(100.1)
    asyncio.run(t())


def test_cooldown_counts_from_entry_not_from_stoploss():
    async def t():
        e, b, m = make({"BTCUSDT": 98.0}, entry_order_type="market", reentry_gap_min="7")
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        b.set_price("BTCUSDT", 100); await e.tick()
        tr = m.open_trade_for(p["id"])
        m.update_trade(tr["id"], entry_time=time.time() - 120)      # entry 10:00, abhi 10:02
        b.set_price("BTCUSDT", 94); await e.tick()                  # SL 10:02
        b.set_price("BTCUSDT", 100); await e.tick()                 # dobara trigger: par gap baaki
        assert len(m.trades_for(p["id"])) == 1 and m.get_plan(p["id"])["status"] == "ARMED"
        assert 280 < e._cooldown_left(m.get_plan(p["id"])) <= 300   # 10:07 tak (5 min aur)
        assert any(r["agent"] == "CooldownBrain" for r in m.recall(p["id"]))
        m.update_trade(tr["id"], entry_time=time.time() - 7 * 60 - 1)   # ab 10:07 ho gaya
        await e.tick()
        assert len(m.trades_for(p["id"])) == 2
    asyncio.run(t())


def test_no_wait_if_gap_already_passed():
    async def t():
        e, b, m = make({"BTCUSDT": 98.0}, entry_order_type="market", reentry_gap_min="7")
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        b.set_price("BTCUSDT", 100); await e.tick()
        m.update_trade(m.open_trade_for(p["id"])["id"], entry_time=time.time() - 600)  # SL 10 min baad laga
        b.set_price("BTCUSDT", 94); await e.tick()
        b.set_price("BTCUSDT", 100); await e.tick()
        assert len(m.trades_for(p["id"])) == 2                       # turant agla trade
    asyncio.run(t())


def test_config_validation(tmp_path):
    c = BrokerConfig(str(tmp_path / "c.json"))
    assert c.get("entry_order_type") == "stop_limit" and c.get("reentry_gap_min") == "7"
    with pytest.raises(ValueError, match="trigger"):
        c.update({"stop_trigger_offset": "40", "stop_limit_offset": "30"})
