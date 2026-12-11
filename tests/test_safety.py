"""Production safety: precision, duplicate-order guard, rate limit, reconcile, backup, heartbeat."""
import asyncio
import json
import time

import httpx
import pytest

from app.brokers.base import OrderUnknown
from app.brokers.paper import PaperBroker
from app.brokers.shark import SharkBroker, parse_rules_response
from app.engine import Engine
from app.memory import BrainMemory
from app.ops import BackupAgent, Heartbeat, ReconcileBrain
from app.precision import PrecisionBrain, parse_rules, round_step

RULES = json.dumps({"BTCUSDT": {"qty_step": 0.001, "price_tick": 0.5, "min_qty": 0.002, "min_notional": 10}})


def make(settings=None, price=98.0, protective=False):
    m = BrainMemory(":memory:")
    b = PaperBroker({"BTCUSDT": price}, protective=protective)
    s = {"entry_order_type": "market", "guard_wait_sec": "30", **(settings or {})}
    return Engine(m, b, 0, settings=s), b, m


# ---------- (2) precision ----------
def test_round_step_is_exact():
    assert round_step(0.123456, 0.001) == 0.123
    assert round_step(0.3, 0.1) == 0.3            # float galti nahi (0.30000000000000004)
    assert round_step(65000.26, 0.5, "nearest") == 65000.5
    assert round_step(1.23, 0) == 1.23            # niyam nahi = koi badlav nahi
    with pytest.raises(ValueError):
        parse_rules('{"BTCUSDT": {"lot": 1}}')


def test_plan_rounded_and_min_checks():
    async def t():
        e, b, m = make({"symbol_rules": RULES})
        p = await e.create_plan("BTCUSDT", "BUY", 100.2, 95.1, 110.4, 0.1239)
        assert (p["quantity"], p["entry"], p["stoploss"], p["target"]) == (0.123, 100.0, 95.0, 110.5)
        assert any(r["agent"] == "PrecisionBrain" for r in m.recall(p["id"]))
        with pytest.raises(ValueError, match="min qty"):
            await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 0.0015)
        with pytest.raises(ValueError, match="min order value"):
            await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 0.05)   # 0.05 x 100 = 5 < 10
        with pytest.raises(ValueError, match="TP1"):
            await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 0.12, tp1=105, tp1_pct=1)
    asyncio.run(t())


def test_orders_sent_on_step_and_tick():
    async def t():
        e, b, m = make({"symbol_rules": RULES, "entry_order_type": "limit", "limit_buffer_pct": "0.13",
                        "limit_wait_sec": "60"})
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 0.2)
        b.set_price("BTCUSDT", 100.2)
        await e.tick()
        rest = list(b.pending.values())[0]
        assert rest["price"] == 100.0 and rest["qty"] == 0.2   # 100.13 -> tick 0.5 par 100.0
        assert m.get_plan(p["id"])["entry_order_id"]
    asyncio.run(t())


def test_shark_rules_response_formats():
    binance = {"symbols": [{"symbol": "BTCUSDT", "filters": [
        {"filterType": "LOT_SIZE", "stepSize": "0.00100000", "minQty": "0.001"},
        {"filterType": "PRICE_FILTER", "tickSize": "0.10"}, {"filterType": "NOTIONAL", "minNotional": "5"}]}]}
    assert parse_rules_response(binance)["BTCUSDT"] == {"qty_step": 0.001, "price_tick": 0.1, "min_qty": 0.001,
                                                        "min_notional": 5.0}
    flat = {"data": [{"pair": "ethusdt", "quantity_precision": 3, "price_precision": 2, "min_quantity": "0.01"}]}
    assert parse_rules_response(flat)["ETHUSDT"] == {"qty_step": 0.001, "price_tick": 0.01, "min_qty": 0.01}


# ---------- (3) duplicate order guard ----------
def test_lost_response_never_doubles_entry():
    async def t():
        e, b, m = make()
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        b.set_price("BTCUSDT", 100)
        b.fail_next = "lost"            # order exchange par laga, jawab timeout me kho gaya
        await e.tick()
        assert len(b.orders) == 1 and m.get_plan(p["id"])["status"] == "ARMED"
        assert len(e.pending_intents()) == 1
        await e.tick()                  # GuardAgent client id se dhoondhta hai, naya order nahi
        await e.tick()
        assert len(b.orders) == 1 and m.get_plan(p["id"])["status"] == "IN_TRADE"
        assert m.open_trade_for(p["id"])["entry_order_id"] == b.orders[0]["id"]
        assert e.pending_intents() == []
    asyncio.run(t())


def test_dropped_order_waits_then_retries_once():
    async def t():
        e, b, m = make({"guard_wait_sec": "5"})
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        b.set_price("BTCUSDT", 100)
        b.fail_next = "drop"            # order pahuncha hi nahi
        await e.tick()
        await e.tick()                  # abhi pakka nahi: wait, koi order nahi
        assert b.orders == [] and len(e.pending_intents()) == 1
        key = f"intents:{p['id']}"      # wait khatam (time aage)
        it = json.loads(m.kv_get(key))
        m.kv_set(key, json.dumps({k: {**v, "at": time.time() - 10} for k, v in it.items()}))
        await e.tick()
        assert len(b.orders) == 1 and m.get_plan(p["id"])["status"] == "IN_TRADE"
        assert "nahi mila" in " ".join(r["decision"] for r in m.recall(p["id"]) if r["agent"] == "GuardAgent")
    asyncio.run(t())


def test_lost_exit_closes_trade_once():
    async def t():
        e, b, m = make()
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        b.set_price("BTCUSDT", 100); await e.tick()
        b.set_price("BTCUSDT", 111)
        b.fail_next = "lost"
        await e.tick()                  # exit laga, jawab gum
        b.set_price("BTCUSDT", 105)     # price wapas: bot ko lagega HOLD, par exit ho chuka hai
        await e.tick()
        assert len(b.orders) == 2 and m.get_plan(p["id"])["status"] == "CLOSED"
        assert [t["outcome"] for t in m.trades_for(p["id"])] == ["TARGET"]
        assert (await b.positions()) == {}
    asyncio.run(t())


def test_lost_protective_order_is_adopted_not_duplicated():
    async def t():
        e, b, m = make(protective=True)
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        b.set_price("BTCUSDT", 100)
        real = b.place_order
        calls = {"n": 0}

        async def flaky(symbol, side, qty, kind, **kw):
            calls["n"] += 1
            if kind == "STOP_MARKET":
                b.fail_next = "lost"
            return await real(symbol, side, qty, kind, **kw)
        b.place_order = flaky
        await e.tick()                  # entry ok, SL ka jawab gum
        assert m.open_trade_for(p["id"])["sl_order_id"] is None
        await e.tick()
        tr = m.open_trade_for(p["id"])
        stops = [o for o in b.pending.values() if o["kind"] == "STOP"]
        assert len(stops) == 1 and tr["sl_order_id"] in b.pending
    asyncio.run(t())


# ---------- (5) rate limit / retry ----------
def shark(handler, **over):
    cfg = {"api_key": "K", "api_secret": "S", "base_url": "https://x.test", "key_header": "api-key",
           "sign_header": "signature", "ts_header": "timestamp", "ticker_path": "/t", "order_path": "/o",
           "order_status_path": "/s", "cancel_path": "/c", "market": "futures", "rate_limit_per_sec": "100", **over}
    b = SharkBroker(cfg, httpx.MockTransport(handler))
    b.max_wait = 0.01
    return b


def test_429_is_retried_with_retry_after():
    n = {"t": 0}

    def h(req):
        n["t"] += 1
        if n["t"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, json={"last_price": "50"})
    b = shark(h)
    assert asyncio.run(b.get_ltp("BTCUSDT")) == 50.0
    assert b.stats["rate_limited"] == 1 and b.stats["retries"] == 1


def test_order_post_5xx_or_timeout_is_unknown_not_retried():
    seen = []

    def h500(req):
        seen.append(json.loads(req.content))
        return httpx.Response(502, text="bad gateway")
    b = shark(h500)
    with pytest.raises(OrderUnknown) as ex:
        asyncio.run(b.place_order("BTCUSDT", "BUY", 1, "MARKET", client_id="ac1ent1"))
    assert len(seen) == 1 and seen[0]["clientOrderId"] == "ac1ent1" and ex.value.client_id == "ac1ent1"

    def htimeout(req):
        raise httpx.ReadTimeout("slow", request=req)
    with pytest.raises(OrderUnknown):
        asyncio.run(shark(htimeout).place_order("BTCUSDT", "SELL", 1, "MARKET", reduce_only=True))

    def hconnect(req):  # connect hi nahi hua = order gaya hi nahi: saaf error
        raise httpx.ConnectError("refused", request=req)
    with pytest.raises(RuntimeError) as ex2:
        asyncio.run(shark(hconnect).place_order("BTCUSDT", "BUY", 1, "MARKET"))
    assert not isinstance(ex2.value, OrderUnknown)


def test_order_post_429_retried_and_find_order():
    n = {"o": 0}

    def h(req):
        body = json.loads(req.content) if req.content else {}
        if req.url.path == "/o":
            n["o"] += 1
            if n["o"] == 1:
                return httpx.Response(429)
            return httpx.Response(200, json={"data": {"id": "X9", "status": "new"}})
        if req.url.path == "/s":
            if body.get("clientOrderId") == "known":
                return httpx.Response(200, json={"data": {"orderId": "X9", "status": "FILLED", "avgPrice": "10"}})
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(404)
    b = shark(h)
    r = asyncio.run(b.place_order("BTCUSDT", "BUY", 1, "LIMIT", price=9, client_id="known"))
    assert r.order_id == "X9" and n["o"] == 2
    f = asyncio.run(b.find_order("BTCUSDT", "known"))
    assert (f.order_id, f.status, f.avg_price) == ("X9", "FILLED", 10.0)
    assert asyncio.run(b.find_order("BTCUSDT", "nope")) is None


def test_rate_limiter_spaces_requests():
    b = shark(lambda req: httpx.Response(200, json={"last_price": "1"}), rate_limit_per_sec="20")

    async def t():
        t0 = time.monotonic()
        await asyncio.gather(*(b.get_ltp("BTCUSDT") for _ in range(5)))
        return time.monotonic() - t0
    assert asyncio.run(t()) >= 0.18   # 5 requests @ 20/s = kam se kam 4 x 50ms


# ---------- (4) reconcile ----------
def test_reconcile_detects_mismatch_and_alerts_once():
    class Note:
        sent = []

        async def send(self, text, raise_errors=False):
            self.sent.append(text)

    async def t():
        e, b, m = make()
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        b.set_price("BTCUSDT", 100); await e.tick()
        note = Note()
        rec = ReconcileBrain(e, note)
        assert (await rec.run())["status"] == "ok"
        b.orders.append({"id": "manual", "symbol": "BTCUSDT", "side": "SELL", "qty": 1, "price": 100})  # app se band
        r = await rec.run()
        assert r["status"] == "mismatch" and "+1" in r["issues"][0]["text"] and "+0" in r["issues"][0]["text"]
        await rec.run()
        assert len(note.sent) == 1     # same farq par dobara alert nahi
        assert m.get_plan(p["id"])["status"] == "IN_TRADE"   # bot ne khud kuch nahi chheda
        assert rec.last()["status"] == "mismatch"
    asyncio.run(t())


def test_reconcile_replaces_missing_exchange_stop():
    async def t():
        e, b, m = make(protective=True)
        p = await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        b.set_price("BTCUSDT", 100); await e.tick()
        old = m.open_trade_for(p["id"])["sl_order_id"]
        await b.cancel_order("BTCUSDT", old)   # kisi ne exchange app se SL hata diya
        r = await ReconcileBrain(e).run()
        new = m.open_trade_for(p["id"])["sl_order_id"]
        assert r["issues"][0]["type"] == "sl_missing" and new and new != old and new in b.pending
    asyncio.run(t())


# ---------- (6) backup ----------
def test_backup_rotation_and_safe_names(tmp_path):
    m = BrainMemory(str(tmp_path / "brain_memory.db"))
    m.remember("X", "y", "z")
    bk = BackupAgent(m, {"backup_keep": "2"}, str(tmp_path / "bk"))
    assert bk.due()
    first = bk.run()
    assert first["ok"] and not bk.due()
    for d in ("2020-01-01", "2020-01-02", "2020-01-03"):
        (tmp_path / "bk" / f"brain_memory-{d}.db").write_bytes(b"x")
    bk.prune()
    names = [f["name"] for f in bk.list()]
    assert len(names) == 2 and first["name"] in names
    for bad in ("../brain_memory.db", "brain_memory-2020-01-01.db/../x", "cfg.json"):
        with pytest.raises((ValueError, FileNotFoundError)):
            bk.path_for(bad)
    import sqlite3
    rows = sqlite3.connect(bk.path_for(first["name"])).execute("SELECT agent FROM brain_log").fetchall()
    assert ("X",) in rows


# ---------- (7) heartbeat ----------
def test_heartbeat_pings_only_when_engine_alive():
    seen = []
    tr = httpx.MockTransport(lambda req: seen.append(str(req.url)) or httpx.Response(200))

    async def t():
        e, b, m = make()
        hb = Heartbeat(e, {"heartbeat_url": "https://hc.test/abc"}, transport=tr)
        assert await hb.ping() is False and seen[-1].startswith("https://hc.test/abc/fail")
        e.poll = 0.05
        e.start()
        await asyncio.sleep(0.1)
        assert await hb.ping() is True and seen[-1] == "https://hc.test/abc"
        assert hb.status()["sent"] == 1
        await e.stop()
        assert await Heartbeat(e, {}).ping() is False   # URL nahi = kuch nahi
    asyncio.run(t())
