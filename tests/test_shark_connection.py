import asyncio
import hashlib
import hmac
import json

import httpx
import pytest

from app.broker_config import BrokerConfig
from app.brokers.paper import PaperBroker
from app.brokers.shark import SharkBroker
from app.engine import Engine
from app.memory import BrainMemory


def cfg(tmp_path, **over):
    c = BrokerConfig(str(tmp_path / "cfg.json"))
    c.update({"api_key": "KEY123", "api_secret": "SECRET", "base_url": "https://x.test", **over})
    return c


def mock_transport(seen):
    def handler(req: httpx.Request):
        seen.append(req)
        if req.url.path == "/api/v1/market/ticker":
            return httpx.Response(200, json={"data": {"symbol": "BTCUSDT", "last_price": "101.5"}})
        if req.url.path == "/api/v1/orders":
            return httpx.Response(200, json={"data": {"id": "ORD1", "avg_price": "101.6", "status": "filled"}})
        if req.url.path == "/api/v1/wallet/balance":
            if req.headers.get("api-key") != "KEY123":
                return httpx.Response(401, json={"error": "bad key"})
            return httpx.Response(200, json={"USDT": 50})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def test_ltp_and_signed_order(tmp_path):
    seen = []
    b = SharkBroker(cfg(tmp_path).values, mock_transport(seen))

    async def t():
        assert await b.get_ltp("BTCUSDT") == 101.5
        res = await b.market_order("BTCUSDT", "BUY", 0.01)
        assert res.order_id == "ORD1" and res.avg_price == 101.6
    asyncio.run(t())

    req = seen[-1]
    body = req.content.decode()
    payload = json.loads(body)
    assert payload["side"] == "BUY" and payload["quantity"] == 0.01 and payload["leverage"] == 1
    assert payload["orderType"] == "MARKET"
    assert req.headers["api-key"] == "KEY123"
    assert req.headers["signature"] == hmac.new(b"SECRET", body.encode(), hashlib.sha256).hexdigest()


def test_sign_mode_ts_method_path_body(tmp_path):
    seen = []
    b = SharkBroker(cfg(tmp_path, sign_mode="ts_method_path_body", market="spot").values, mock_transport(seen))
    asyncio.run(b.market_order("BTCUSDT", "SELL", 1))
    req = seen[-1]
    ts, body = req.headers["timestamp"], req.content.decode()
    assert "leverage" not in json.loads(body)
    expected = hmac.new(b"SECRET", (ts + "POST/api/v1/orders" + body).encode(), hashlib.sha256).hexdigest()
    assert req.headers["signature"] == expected


def test_test_connection_reports_both(tmp_path):
    b = SharkBroker(cfg(tmp_path).values, mock_transport([]))
    r = asyncio.run(b.test_connection())
    assert r["public_ok"] and r["private_ok"] and r["ltp"] == 101.5


def test_config_masks_secret_and_keeps_it(tmp_path):
    c = cfg(tmp_path)
    m = c.masked()
    assert "SECRET" not in json.dumps(m) and m["has_credentials"]
    c.update({"api_secret": "", "api_key": m["api_key"]})  # masked/khaali = purana rahe
    assert c.get("api_secret") == "SECRET" and c.get("api_key") == "KEY123"
    assert BrokerConfig(str(tmp_path / "cfg.json")).get("api_secret") == "SECRET"  # file me save
    with pytest.raises(ValueError):
        c.update({"sign_mode": "weird"})


def test_missing_credentials_refused():
    with pytest.raises(RuntimeError):
        SharkBroker({"api_key": "", "api_secret": "", "base_url": "https://x.test"})


def test_broker_switch_blocked_with_active_plan(tmp_path):
    async def t():
        eng = Engine(BrainMemory(":memory:"), PaperBroker({"BTCUSDT": 98}), 0)
        await eng.create_plan("BTCUSDT", "BUY", 100, 95, 110, 1)
        with pytest.raises(ValueError):
            await eng.set_broker(PaperBroker())
    asyncio.run(t())
