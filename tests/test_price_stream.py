"""Feature 5: WebSocket real-time price feed."""
import asyncio
import json

import websockets

from app.brokers.paper import PaperBroker
from app.engine import Engine
from app.memory import BrainMemory
from app.price_stream import PriceStream, extract_prices


def test_extract_prices_formats():
    assert extract_prices({"symbol": "btcusdt", "last_price": "101.5"}) == [("BTCUSDT", 101.5)]
    assert extract_prices({"data": [{"s": "ETHUSDT", "p": 3000}, {"s": "SOLUSDT", "p": "200"}]}) == \
        [("ETHUSDT", 3000.0), ("SOLUSDT", 200.0)]
    assert extract_prices({"pair": "BTCUSDT", "tick": {"lp": 99}}, price_key="lp") == [("BTCUSDT", 99.0)]
    assert extract_prices({"type": "pong"}) == []


def test_engine_reacts_to_websocket_tick_without_polling():
    async def t():
        subs, clients = [], []

        async def handler(ws):
            clients.append(ws)
            async for m in ws:
                subs.append(json.loads(m))

        async with websockets.serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            cfg = {"ws_url": f"ws://127.0.0.1:{port}", "ws_subscribe": '{"op":"subscribe","symbol":"{symbol}"}'}
            broker = PaperBroker({"BTCUSDT": 98})
            e = Engine(BrainMemory(":memory:"), broker, poll_seconds=60)  # polling bahut slow
            e.min_tick_gap = 0
            stream = PriceStream(cfg)
            e.attach_stream(stream)
            stream.start()
            pid = (await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1))["id"]
            e.start()
            for _ in range(100):
                if subs:
                    break
                await asyncio.sleep(0.02)
            assert subs == [{"op": "subscribe", "symbol": "BTCUSDT"}]
            assert stream.connected

            broker.prices["BTCUSDT"] = 100  # fill price
            await clients[0].send(json.dumps({"symbol": "BTCUSDT", "last_price": 100}))
            for _ in range(100):
                if e.m.get_plan(pid)["status"] == "IN_TRADE":
                    break
                await asyncio.sleep(0.02)
            assert e.m.get_plan(pid)["status"] == "IN_TRADE"  # 60s poll ke bina, turant
            await e.stop()
            await stream.stop()
    asyncio.run(t())


def test_falls_back_to_rest_when_stream_down():
    async def t():
        stream = PriceStream({"ws_url": "ws://127.0.0.1:9"})  # koi server nahi
        e = Engine(BrainMemory(":memory:"), PaperBroker({"BTCUSDT": 98}), 0)
        e.attach_stream(stream)
        stream.start()
        pid = (await e.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1))["id"]
        e.broker.set_price("BTCUSDT", 100)
        await e.tick()
        assert e.m.get_plan(pid)["status"] == "IN_TRADE"
        await asyncio.sleep(0.05)
        assert not stream.connected
        await stream.stop()
    asyncio.run(t())


def test_stale_stream_price_ignored():
    s = PriceStream({"ws_url": "x"}, max_age=5)
    s.prices["BTCUSDT"] = (100.0, 0)  # bahut purana
    assert s.get("BTCUSDT") is None
