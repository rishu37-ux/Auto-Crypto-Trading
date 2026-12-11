"""Shark Exchange live broker adapter.

IMPORTANT: Shark Exchange ke official API docs se endpoint paths, header names
aur signature format ek baar verify kar lo. Sab kuch .env se configurable hai,
code badalne ki zarurat nahi padni chahiye:

    SHARK_BASE_URL, SHARK_TICKER_PATH, SHARK_ORDER_PATH,
    SHARK_KEY_HEADER, SHARK_SIGN_HEADER

Default signing: HMAC-SHA256(secret, json_body) as hex, jisme body ke andar
millisecond "timestamp" hota hai (Indian crypto exchanges ka common pattern).
Agar Shark ka format alag hai to sirf `_sign()` badalna hoga.
"""
import hashlib
import hmac
import json
import os
import time

import httpx

from .base import Broker, OrderResult


def _first(d: dict, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d[k]
    return default


class SharkBroker(Broker):
    name = "shark"

    def __init__(self):
        self.key = os.getenv("SHARK_API_KEY", "")
        self.secret = os.getenv("SHARK_API_SECRET", "")
        self.base = os.getenv("SHARK_BASE_URL", "https://api.sharkexchange.in").rstrip("/")
        self.ticker_path = os.getenv("SHARK_TICKER_PATH", "/api/v1/market/ticker")
        self.order_path = os.getenv("SHARK_ORDER_PATH", "/api/v1/orders")
        self.key_header = os.getenv("SHARK_KEY_HEADER", "X-AUTH-APIKEY")
        self.sign_header = os.getenv("SHARK_SIGN_HEADER", "X-AUTH-SIGNATURE")
        if not self.key or not self.secret:
            raise RuntimeError("SHARK_API_KEY / SHARK_API_SECRET .env me set karo")
        self.client = httpx.AsyncClient(base_url=self.base, timeout=10)

    def _sign(self, body: str) -> str:
        return hmac.new(self.secret.encode(), body.encode(), hashlib.sha256).hexdigest()

    async def get_ltp(self, symbol: str) -> float:
        r = await self.client.get(self.ticker_path, params={"symbol": symbol})
        r.raise_for_status()
        data = r.json()
        if isinstance(data, list):  # some APIs return all tickers
            data = next((t for t in data if str(_first(t, "symbol", "market", "pair")).upper() == symbol), {})
        data = _first(data, "data", default=data) if isinstance(data, dict) else data
        price = _first(data, "last_price", "lastPrice", "ltp", "price", "last")
        if price is None:
            raise RuntimeError(f"Ticker response me price nahi mila: {data}")
        return float(price)

    async def market_order(self, symbol: str, side: str, quantity: float) -> OrderResult:
        payload = {
            "symbol": symbol,
            "side": side.lower(),
            "order_type": "market_order",
            "quantity": quantity,
            "timestamp": int(time.time() * 1000),
        }
        body = json.dumps(payload, separators=(",", ":"))
        headers = {
            "Content-Type": "application/json",
            self.key_header: self.key,
            self.sign_header: self._sign(body),
        }
        r = await self.client.post(self.order_path, content=body, headers=headers)
        r.raise_for_status()
        data = r.json()
        order = _first(data, "data", "order", default=data)
        if isinstance(order, list):
            order = order[0] if order else {}
        oid = str(_first(order, "id", "order_id", "orderId", default="?"))
        avg = _first(order, "avg_price", "avgPrice", "price_per_unit", "price")
        avg = float(avg) if avg else await self.get_ltp(symbol)
        return OrderResult(order_id=oid, avg_price=avg, status=str(_first(order, "status", default="PLACED")))
