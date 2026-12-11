import asyncio
import time

import httpx
import pytest

from app.brokers.paper import PaperBroker
from app.engine import Engine
from app.memory import BrainMemory
from app.notifier import Notifier


class FakeNotifier:
    def __init__(self):
        self.sent = []

    async def send(self, text, raise_errors=False):
        self.sent.append(text)
        return True


async def setup(**kw):
    b = PaperBroker({"BTCUSDT": 98, "ETHUSDT": 3000})
    n = FakeNotifier()
    e = Engine(BrainMemory(":memory:"), b, 0, n)
    pid = (await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1, **kw))["id"]
    return e, b, n, pid


async def walk(e, b, prices, sym="BTCUSDT"):
    for p in prices:
        b.set_price(sym, p)
        await e.tick()


def test_expiry_only_while_armed():
    async def t():
        e, b, n, pid = await setup(valid_hours=1)
        e.m.update_plan(pid, expires_at=time.time() - 1)
        await walk(e, b, [100])  # trigger price, but expired first
        assert e.m.get_plan(pid)["status"] == "EXPIRED"
        assert e.m.trades_for(pid) == []
        assert any("EXPIRED" in s for s in n.sent)
    asyncio.run(t())


def test_alerts_for_full_cycle():
    async def t():
        e, b, n, pid = await setup()
        await walk(e, b, [100, 95, 100, 110])
        text = "\n".join(n.sent)
        for word in ("ARMED", "ENTRY", "STOPLOSS", "repeat", "TARGET", "System band"):
            assert word in text
    asyncio.run(t())


def test_stop_all_squares_off_everything():
    async def t():
        e, b, n, pid = await setup()
        pid2 = (await e.create_plan("ETHUSDT", "SELL", 2990, 3100, 2800, 1))["id"]
        await walk(e, b, [100])  # BTC plan in trade, ETH plan still armed
        assert await e.stop_all() == 2
        assert {e.m.get_plan(i)["status"] for i in (pid, pid2)} == {"CANCELLED"}
        assert b.orders[-1]["side"] == "SELL" and e.m.active_plans() == []
    asyncio.run(t())


def test_stats():
    async def t():
        e, b, n, pid = await setup()
        await walk(e, b, [100, 95, 100, 110])
        s = e.m.stats()
        assert (s["wins"], s["losses"], s["win_rate"]) == (1, 1, 50.0)
        assert s["total_pnl"] == pytest.approx(5)
        assert s["max_drawdown"] == pytest.approx(5)
        assert s["by_symbol"][0]["symbol"] == "BTCUSDT" and len(e.m.history()) == 2
    asyncio.run(t())


def test_error_alert_not_repeated():
    async def t():
        e, b, n, pid = await setup()

        async def boom(*a):
            raise RuntimeError("API down")
        b.get_ltp = boom
        for _ in range(5):
            await e.tick()
        assert sum("API down" in s for s in n.sent) == 1
    asyncio.run(t())


def test_telegram_notifier_request():
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={"ok": True})
    cfg = {"telegram_token": "123:ABC", "telegram_chat_id": "42"}
    ok = asyncio.run(Notifier(cfg, httpx.MockTransport(handler)).send("hi"))
    assert ok and seen[0].url.path == "/bot123:ABC/sendMessage"
    assert b'"chat_id":"42"' in seen[0].content.replace(b" ", b"")
    assert asyncio.run(Notifier({}).send("x")) is False  # off = chup chaap skip


def test_old_database_migrates(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE plans (id INTEGER PRIMARY KEY, symbol TEXT, side TEXT, entry REAL, stoploss REAL,"
              " target REAL, quantity REAL, max_trades INTEGER, status TEXT, trigger_dir TEXT,"
              " trades_done INTEGER DEFAULT 0, close_reason TEXT, created_at REAL, updated_at REAL)")
    c.commit(); c.close()
    m = BrainMemory(str(db))
    pid = m.create_plan("BTCUSDT", "BUY", 1, 0.5, 2, 1, 3, expires_at=123.0)
    assert m.get_plan(pid)["expires_at"] == 123.0
