"""Feature 7: Telegram commands."""
import asyncio
import re

import httpx

from app.brokers.paper import PaperBroker
from app.engine import Engine
from app.memory import BrainMemory
from app.telegram_bot import TelegramCommander

CHAT = "42"


def make():
    e = Engine(BrainMemory(":memory:"), PaperBroker({"BTCUSDT": 98}), 0)
    return e, TelegramCommander({"telegram_token": "T", "telegram_chat_id": CHAT}, e)


def code(reply):
    return re.search(r"/confirm (\d{4})", reply).group(1)


def test_unknown_chat_ignored():
    e, t = make()
    assert asyncio.run(t.handle(999, "/status")) is None


def test_arm_needs_confirm():
    async def go():
        e, t = make()
        r = await t.handle(CHAT, "/arm btcusdt buy 100 95 110 0.5 2")
        assert "/confirm" in r and e.m.all_plans() == []
        assert "galat" in await t.handle(CHAT, "/confirm 0000")
        r2 = await t.handle(CHAT, f"/confirm {code(r)}")
        assert "ARMED" in r2
        p = e.m.all_plans()[0]
        assert (p["symbol"], p["side"], p["quantity"], p["max_trades"]) == ("BTCUSDT", "BUY", 0.5, 2)
        assert "galat" in await t.handle(CHAT, f"/confirm {code(r)}")  # ek hi baar
    asyncio.run(go())


def test_arm_validation_rejected_before_confirm():
    async def go():
        e, t = make()
        r = await t.handle(CHAT, "/arm BTCUSDT BUY 100 105 110 1")
        assert r.startswith("❌")
    asyncio.run(go())


def test_cancel_and_stopall_and_status():
    async def go():
        e, t = make()
        await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        await e.create_plan("BTCUSDT", "SELL", 90, 95, 80, 1)
        assert "#1" in await t.handle(CHAT, "/status")
        r = await t.handle(CHAT, "/cancel 1")
        assert "cancelled" in await t.handle(CHAT, f"/confirm {code(r)}")
        r = await t.handle(CHAT, "/stopall")
        assert "1 plan band" in await t.handle(CHAT, f"/confirm {code(r)}")
        assert e.m.active_plans() == []
        assert "Total PnL" in await t.handle(CHAT, "/pnl")
        assert "BUY" in await t.handle(CHAT, "/suggest BTCUSDT")
        assert "Commands" in await t.handle(CHAT, "/help")
    asyncio.run(go())


def test_long_poll_loop_replies():
    async def go():
        e, t = make()
        sent = []

        def handler(req):
            if req.url.path.endswith("/getUpdates"):
                if t._offset == 0:
                    return httpx.Response(200, json={"ok": True, "result": [
                        {"update_id": 7, "message": {"chat": {"id": 42}, "text": "/help"}},
                        {"update_id": 8, "message": {"chat": {"id": 666}, "text": "/stopall"}}]})
                return httpx.Response(200, json={"ok": True, "result": []})
            sent.append(req)
            return httpx.Response(200, json={"ok": True})
        t._transport = httpx.MockTransport(handler)
        t.start()
        for _ in range(50):
            if sent:
                break
            await asyncio.sleep(0.01)
        await t.stop()
        assert t._offset == 9 and len(sent) == 1  # sirf apni chat ko jawab
    asyncio.run(go())
