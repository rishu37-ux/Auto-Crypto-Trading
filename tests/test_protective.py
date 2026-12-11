"""Feature 1: broker-side SL/TP (exchange par protective orders)."""
import asyncio

from app.brokers.base import OrderStatus
from app.brokers.paper import PaperBroker
from app.engine import Engine
from app.memory import BrainMemory


async def setup(start=98, side="BUY", entry=100, sl=95, tp=110):
    b = PaperBroker({"BTCUSDT": start}, protective=True)
    e = Engine(BrainMemory(":memory:"), b, 0)
    pid = (await e.create_plan("BTCUSDT", side, entry, sl, tp, 1))["id"]
    return e, b, pid


def test_orders_placed_on_exchange_after_entry():
    async def t():
        e, b, pid = await setup()
        b.set_price("BTCUSDT", 100); await e.tick()
        kinds = sorted((o["kind"], o["side"], o["price"]) for o in b.pending.values())
        assert kinds == [("STOP", "SELL", 95), ("TP", "SELL", 110)]
        tr = e.m.open_trade_for(pid)
        assert tr["sl_order_id"] and tr["tp_order_id"]
    asyncio.run(t())


def test_exchange_fills_sl_while_bot_is_down():
    async def t():
        e, b, pid = await setup()
        b.set_price("BTCUSDT", 100); await e.tick()
        # bot "band" hai: price SL se neeche gaya aur wapas upar aa gaya, bot ne dekha hi nahi
        b.set_price("BTCUSDT", 94)
        b.set_price("BTCUSDT", 99)
        assert b.pending.get(next(iter(b.pending))) ["kind"] == "TP"  # stop fill ho chuka, TP baaki
        await e.tick()  # bot wapas aaya
        trades = e.m.trades_for(pid)
        assert trades[0]["outcome"] == "STOPLOSS" and trades[0]["exit_fill"] == 94
        assert b.pending == {}  # bacha hua TP order cancel
        assert e.m.get_plan(pid)["status"] == "ARMED"  # repeat
        # market exit order kabhi nahi bheja gaya (sirf entry + stop fill)
        assert [o.get("kind") for o in b.orders] == [None, "STOP"]
    asyncio.run(t())


def test_exchange_fills_target_closes_system():
    async def t():
        e, b, pid = await setup()
        b.set_price("BTCUSDT", 100); await e.tick()
        b.set_price("BTCUSDT", 111)
        await e.tick()
        assert e.m.trades_for(pid)[0]["outcome"] == "TARGET"
        assert e.m.trades_for(pid)[0]["exit_fill"] == 110
        assert e.m.get_plan(pid)["status"] == "CLOSED" and b.pending == {}
    asyncio.run(t())


def test_full_three_trades_with_protective_orders():
    async def t():
        e, b, pid = await setup()
        for p in [100, 95, 100, 95, 100, 95, 100]:
            b.set_price("BTCUSDT", p); await e.tick()
        assert [t["outcome"] for t in e.m.trades_for(pid)] == ["STOPLOSS"] * 3
        assert e.m.get_plan(pid)["status"] == "CLOSED" and b.pending == {}
    asyncio.run(t())


def test_placement_failure_falls_back_to_bot_monitoring():
    async def t():
        e, b, pid = await setup()

        real = b.place_order

        async def broken(symbol, side, qty, kind, **kw):
            if kind == "STOP_MARKET":
                raise RuntimeError("stop orders not supported")
            return await real(symbol, side, qty, kind, **kw)
        b.place_order = broken
        b.set_price("BTCUSDT", 100); await e.tick()
        assert e.m.open_trade_for(pid)["sl_order_id"] is None
        b.set_price("BTCUSDT", 110); await e.tick()
        assert e.m.trades_for(pid)[0]["outcome"] == "TARGET"
        log = " ".join(r["decision"] for r in e.m.recall(pid))
        assert "Bot khud SL/TP monitor" in log
    asyncio.run(t())


def test_no_double_exit_if_exchange_fills_during_cancel():
    async def t():
        e, b, pid = await setup()
        b.set_price("BTCUSDT", 100); await e.tick()
        tr = e.m.open_trade_for(pid)
        real_cancel = b.cancel_order

        async def racy_cancel(symbol, oid):
            # cancel request jaate jaate exchange ne stop fill kar diya
            if oid == tr["sl_order_id"]:
                b.pending.pop(oid, None)
                b.status[oid] = OrderStatus("FILLED", 95)
                return
            await real_cancel(symbol, oid)
        b.cancel_order = racy_cancel
        b.prices["BTCUSDT"] = 95  # price set bina matching ke (bot ka backup path)
        await e.tick()
        exits = [o for o in b.orders if o["side"] == "SELL"]
        assert len(exits) == 0  # bot ne market exit nahi bheja
        assert e.m.trades_for(pid)[0]["outcome"] == "STOPLOSS"
    asyncio.run(t())


def test_cancel_plan_removes_exchange_orders():
    async def t():
        e, b, pid = await setup()
        b.set_price("BTCUSDT", 100); await e.tick()
        await e.cancel_plan(pid)
        assert b.pending == {}
        assert e.m.get_plan(pid)["status"] == "CANCELLED"
    asyncio.run(t())
