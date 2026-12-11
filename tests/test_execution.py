import asyncio
import json

import pytest

from app.broker_config import BrokerConfig
from app.brokers.paper import PaperBroker
from app.brokers.shark import SharkBroker
from app.engine import Engine
from app.memory import BrainMemory


def run(coro):
    return asyncio.run(coro)


def make(start=98.0, protective=False, **settings):
    b = PaperBroker({"BTCUSDT": start}, protective=protective)
    s = {"limit_wait_sec": "0", **settings}
    return Engine(BrainMemory(":memory:"), b, 0, settings=s), b


async def walk(e, b, prices):
    for p in prices:
        b.set_price("BTCUSDT", p)
        await e.tick()


def test_limit_fills_when_marketable():
    async def t():
        e, b = make(entry_order_type="limit")
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        await walk(e, b, [100.05])
        tr = e.m.open_trade_for(p["id"])
        assert tr and tr["entry_fill"] == 100.05
        assert b.orders[-1]["kind"] == "LIMIT"
    run(t())


def test_limit_not_filled_falls_back_to_market_within_slippage():
    async def t():
        e, b = make(entry_order_type="auto", max_slippage_pct="0.5")
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        await walk(e, b, [100.3])           # limit 100.1 se upar: limit pada rehta hai
        assert e.m.get_plan(p["id"])["entry_order_kind"] == "T:LIMIT"
        await walk(e, b, [100.3])           # wait 0s khatam -> market
        tr = e.m.open_trade_for(p["id"])
        assert tr and tr["entry_fill"] == 100.3
        st = {r["kind"]: r for r in e.execb.stats()}
        assert st["LIMIT"]["fill_rate"] == 0 and st["MARKET"]["fill_rate"] == 100
    run(t())


def test_no_chasing_beyond_max_slippage():
    async def t():
        e, b = make(entry_order_type="auto", max_slippage_pct="0.5")
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        await walk(e, b, [102, 102])        # 2% door: market nahi
        plan = e.m.get_plan(p["id"])
        assert plan["status"] == "ARMED" and not plan["entry_order_id"] and not b.pending
        assert e.m.open_trade_for(p["id"]) is None
    run(t())


def test_wait_fallback_keeps_trying_limit():
    async def t():
        e, b = make(entry_order_type="limit", limit_fallback="wait")
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        await walk(e, b, [100.3, 100.3])    # limit laga, nahi bhara, cancel
        assert e.m.open_trade_for(p["id"]) is None
        await walk(e, b, [100.05])          # wapas paas aaya: naya limit bhar gaya
        assert e.m.open_trade_for(p["id"])["entry_fill"] == 100.05
    run(t())


def test_stop_market_rests_on_exchange_and_fills():
    async def t():
        e, b = make(entry_order_type="stop_market")
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        await e.tick()
        plan = e.m.get_plan(p["id"])
        assert plan["entry_order_kind"] == "R:STOP_MARKET"
        assert [o["kind"] for o in b.pending.values()] == ["STOP"]
        b.set_price("BTCUSDT", 100.4)       # exchange ne khud trigger kiya (bot ke bina)
        assert not b.pending
        await e.tick()
        tr = e.m.open_trade_for(p["id"])
        assert tr and tr["entry_fill"] == 100.4
    run(t())


def test_pullback_uses_resting_limit_and_repeat_replaces_it():
    async def t():
        e, b = make(start=103.0, entry_order_type="stop_market")
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1, max_trades=2)
        await e.tick()
        assert e.m.get_plan(p["id"])["entry_order_kind"] == "R:LIMIT"
        await walk(e, b, [99.5, 94])        # limit 100 par bhara, phir SL
        assert [t["outcome"] for t in e.m.trades_for(p["id"])] == ["STOPLOSS"]
        assert e.m.trades_for(p["id"])[0]["entry_fill"] == 100
        await e.tick()                      # repeat: naya entry order exchange par
        plan = e.m.get_plan(p["id"])
        assert plan["status"] == "ARMED" and plan["entry_order_id"]
    run(t())


def test_stop_limit_gap_falls_back():
    async def t():
        e, b = make(entry_order_type="stop_limit", max_slippage_pct="1")
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        await e.tick()
        await walk(e, b, [100.5])           # trigger, par limit 100.1 se upar gap: nahi bhara
        assert e.m.open_trade_for(p["id"]) is None or e.m.open_trade_for(p["id"])["entry_fill"] == 100.5
        await e.tick()
        tr = e.m.open_trade_for(p["id"])
        assert tr and tr["entry_fill"] == 100.5
        assert any(r["kind"] == "STOP_LIMIT" and r["fill_rate"] == 0 for r in e.execb.stats())
    run(t())


def test_cancel_plan_cancels_resting_entry():
    async def t():
        e, b = make(entry_order_type="stop_market")
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        await e.tick()
        assert b.pending
        await e.cancel_plan(p["id"])
        assert not b.pending and e.m.get_plan(p["id"])["status"] == "CANCELLED"
    run(t())


def test_expiry_cancels_resting_entry():
    async def t():
        e, b = make(entry_order_type="stop_market")
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1, valid_hours=1)
        await e.tick()
        e.m.update_plan(p["id"], expires_at=1)
        await e.tick()
        assert not b.pending and e.m.get_plan(p["id"])["status"] == "EXPIRED"
    run(t())


def test_per_plan_order_type_overrides_settings():
    async def t():
        e, b = make(entry_order_type="stop_market")
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1, order_type="market")
        await e.tick()
        assert not b.pending
        await walk(e, b, [101])
        assert e.m.open_trade_for(p["id"])["entry_fill"] == 101
        with pytest.raises(ValueError):
            await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1, order_type="iceberg")
    run(t())


def test_exit_types_limit_tp_and_stop_limit_sl():
    async def t():
        e, b = make(protective=True, entry_order_type="market", tp_exit_type="limit", sl_exit_type="stop_limit")
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        await walk(e, b, [100])
        kinds = sorted(o["kind"] for o in b.pending.values())
        assert kinds == ["LIMIT", "STOP_LIMIT"]
        b.set_price("BTCUSDT", 111)         # exchange par TP limit bhara
        await e.tick()
        assert [t["outcome"] for t in e.m.trades_for(p["id"])] == ["TARGET"]
        assert any(r["purpose"] == "tp" and r["kind"] == "LIMIT" for r in e.execb.stats())
    run(t())


def test_advice_recommends_auto_when_limits_rarely_fill():
    e, _ = make()
    plan = {"id": 1, "symbol": "BTCUSDT"}
    for i in range(6):
        e.execb.record(plan, "entry", "LIMIT", "BUY", 100, 100 if i == 0 else None, i == 0)
        e.execb.record(plan, "entry", "MARKET", "BUY", 100, 100.05, True)
    adv = e.execb.advise()
    assert any("Limit entry sirf 17%" in t for t in adv["tips"])
    assert adv["best_entry"]["kind"] == "MARKET"


def test_shark_payload_for_each_kind(tmp_path):
    c = BrokerConfig(str(tmp_path / "c.json"))
    c.update({"api_key": "K", "api_secret": "S", "base_url": "https://x.test"})
    b = SharkBroker(c.values)
    p = b.order_payload("BTCUSDT", "BUY", 1, "STOP_LIMIT", price=100.1, stop_price=100)
    assert (p["orderType"], p["side"], p["price"], p["stopPrice"]) == ("STOP_LIMIT", "BUY", 100.1, 100)
    assert "reduce_only" not in p and p["leverage"] == 1
    p = b.order_payload("BTCUSDT", "SELL", 1, "LIMIT", price=110, reduce_only=True)
    assert p["orderType"] == "LIMIT" and p["reduce_only"] and "leverage" not in p and "stopPrice" not in p
    c.update({"side_case": "lower", "limit_order_type": "limit_order", "order_type_field": "order_type"})
    p = b.order_payload("BTCUSDT", "SELL", 1, "LIMIT", price=110)
    assert p["order_type"] == "limit_order" and p["side"] == "sell"
    with pytest.raises(ValueError):
        c.update({"entry_order_type": "iceberg"})
